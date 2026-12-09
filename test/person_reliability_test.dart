import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:navisense/services/safety_tts_service.dart';
import 'package:navisense/services/safety_diagnostics.dart';

import '../tool/person_confirmation_experiment.dart';
import 'safety_tts_service_test.dart' show FakeTts;

void main() {
  final recordings = <Map<String, Object?>>[];
  late DateTime origin;
  late int elapsed;
  late FakeTts engine;
  late SafetyTtsService service;
  late List<Map<String, Object?>> events;
  setUp(() {
    origin = DateTime.utc(2026, 11, 23);
    elapsed = 0;
    engine = FakeTts();
    events = [];
    service = SafetyTtsService(
      tts: engine,
      clock: () => origin.add(Duration(milliseconds: elapsed)),
      diagnostics: SafetyDiagnostics(
        monotonicUs: () => elapsed * 1000,
        sink: events.add,
      ),
    );
  });
  Map<String, Object> person({
    double confidence = .9,
    double x = 40,
    double width = 10,
  }) => {
    'class_name': 'Person',
    'class_id': 3,
    'confidence': confidence,
    'bbox': [x, 5, x + width, 95],
  };
  List<SafetyAlert> frame(List<Map<String, Object>> objects) => service
      .onDetections(detections: objects, imageWidth: 100, imageHeight: 100);
  List<SafetyAlert> confirm(List<Map<String, Object>> objects) {
    frame(objects);
    elapsed += 200;
    return frame(objects);
  }

  void scenario(String name, Future<void> Function(WidgetTester) run) {
    testWidgets(name, (tester) async {
      try {
        await run(tester);
      } finally {
        if (const bool.fromEnvironment('TZ13_WRITE_SIMULATION')) {
          recordings.add({
            'scenario': name,
            'scope': 'SYNTHETIC_LOGIC_ONLY',
            'spoken': List<String>.of(engine.spoken),
            'native_stops_before_cleanup': engine.stops,
            'events': List<Map<String, Object?>>.of(events),
          });
          File('docs/tz13_safety_simulation.json').writeAsStringSync(
            const JsonEncoder.withIndent('  ').convert(recordings),
          );
        }
        await service.dispose();
        await tester.pump();
      }
    });
  }

  scenario('TZ13 G1 central Person is confirmed and spoken', (tester) async {
    expect(confirm([person()]).single.priority, 3);
    await tester.pump();
    expect(engine.spoken, ['Впереди человек']);
    engine.complete();
    await tester.pump();
    expect(events.any((e) => e['event'] == 'WARNING_SPOKEN'), isTrue);
  });
  scenario(
    'TZ13 G2 confidence below the person threshold (.15) suppresses; experimental confirmation needs three observations',
    (tester) async {
      final experiment = PersonConfirmationExperiment();
      for (final time in [0, 120, 240]) {
        elapsed = time;
        expect(frame([person(confidence: .12)]), isEmpty);
        expect(
          experiment.observe(trackId: 1, milliseconds: time, confidence: .45),
          time == 240,
        );
      }
      await tester.pump();
      expect(engine.spoken, isEmpty);
      expect(events.any((e) => e['reason'] == 'LOW_CONFIDENCE'), isTrue);
    },
  );
  scenario(
    'TZ13 G3 large nearby-looking box gives P1 without invented distance',
    (tester) async {
      final alert = confirm([person(x: 5, width: 90)]).single;
      expect(alert.priority, 3);
      expect(alert.distanceValidUntil, isNull);
      await tester.pump();
      expect(engine.spoken.single, 'Впереди человек');
    },
  );
  scenario('TZ13 G4 grouping retains an individual reliable P0', (
    tester,
  ) async {
    final objects = [person(x: 35), person(x: 45), person(x: 55)];
    expect(confirm(objects), hasLength(1));
    await tester.pump();
    service.onFrame([
      ...frame(objects),
      SafetyAlert(
        key: 'verified-immediate',
        text: 'Осторожно, впереди человек',
        priority: 4,
        observedAt: origin.add(Duration(milliseconds: elapsed)),
      ),
    ]);
    await tester.pump();
    expect(engine.spoken.last, 'Осторожно, впереди человек');
    expect(engine.maxActive, 1);
  });
  scenario('TZ13 G5 Person preempts VLM description through the same engine', (
    tester,
  ) async {
    final description = service.speakMessage(
      'На снимке видна улица',
      owner: Object(),
    );
    await tester.pump();
    confirm([person()]);
    await tester.pump();
    expect(engine.spoken, ['На снимке видна улица', 'Впереди человек']);
    // The interrupted description resumes after the warning, not lost.
    engine.complete();
    await tester.pump();
    expect(engine.spoken.last, 'На снимке видна улица');
    engine.complete();
    await tester.pump();
    await description;
    expect(engine.maxActive, 1);
  });
  scenario('TZ13 G6 a moving person retains its ID through one missing frame', (
    tester,
  ) async {
    final before = confirm([person()]).single.cooldownKeys;
    await tester.pump();
    engine.complete();
    await tester.pump();
    elapsed += 100;
    frame([]);
    elapsed += 100;
    expect(frame([person(x: 42)]).single.cooldownKeys, before);
    await tester.pump();
    expect(engine.spoken, hasLength(1));
  });
  scenario(
    'TZ13 G7 second central person is independent of previous cooldown',
    (tester) async {
      final first = confirm([person(x: 35)]).single;
      await tester.pump();
      engine.complete();
      await tester.pump();
      elapsed += 100;
      frame([person(x: 55)]);
      elapsed += 200;
      final second = frame([person(x: 55)]).single;
      await tester.pump();
      expect(second.cooldownKeys, isNot(first.cooldownKeys));
      expect(engine.spoken, hasLength(2));
    },
  );
  scenario(
    'TZ13 G8 confidence oscillation with single-frame dips does not restart or chop speech',
    (tester) async {
      confirm([person()]);
      await tester.pump();
      // Dips below the .25 person threshold.
      for (final confidence in [.61, .2, .62, .59, .9, .1, .8, .2, .7]) {
        elapsed += 100;
        frame([person(confidence: confidence)]);
        await tester.pump(const Duration(milliseconds: 100));
      }
      expect(engine.spoken, ['Впереди человек']);
      expect(engine.stops, 0);
      engine.complete();
      await tester.pump();
      expect(service.isSpeaking, isFalse);
    },
  );
  scenario(
    'TZ13 adaptive proposal comparison at 100ms cadence is simulation, not model accuracy',
    (tester) async {
      final proposal = PersonConfirmationExperiment();
      int? baselineAt, proposalAt;
      for (final time in [0, 100, 200]) {
        elapsed = time;
        if (frame([person()]).isNotEmpty) baselineAt ??= time;
        if (proposal.observe(trackId: 1, milliseconds: time, confidence: .9)) {
          proposalAt ??= time;
        }
      }
      expect(baselineAt, 200);
      expect(proposalAt, 100);
      // A persistent false box is a counterexample to adopting the proposal
      // from its faster positive example alone.
      final falseBox = PersonConfirmationExperiment();
      final confirmed = [0, 120, 240]
          .map(
            (t) =>
                falseBox.observe(trackId: 9, milliseconds: t, confidence: .45),
          )
          .toList();
      expect(confirmed, [false, false, true]);
      expect(
        PersonConfirmationExperiment().observe(
          trackId: 1,
          milliseconds: 0,
          confidence: .99,
        ),
        isFalse,
      );
      if (const bool.fromEnvironment('TZ13_WRITE_SIMULATION')) {
        File('docs/tz13_confirmation_experiment.json').writeAsStringSync(
          const JsonEncoder.withIndent('  ').convert({
            'scope': 'SYNTHETIC_LOGIC_ONLY',
            'cadence_ms': 100,
            'high_confidence_baseline_confirmation_ms': baselineAt,
            'high_confidence_proposal_confirmation_ms': proposalAt,
            'low_confidence_three_observations_ms': 240,
            'persistent_false_box_baseline_confirmed': false,
            'persistent_false_box_proposal_confirmed': true,
            'production_changed': false,
            'real_model_precision_or_recall_measured': false,
          }),
        );
      }
      await tester.pump();
    },
  );
}
