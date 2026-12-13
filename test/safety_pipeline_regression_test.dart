import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:navisense/services/safety_tts_service.dart';
import 'package:navisense/services/safety_diagnostics.dart';
import 'package:navisense/services/yolo_postprocessor.dart';
import 'package:navisense/services/yolo_preprocessor.dart';

import 'safety_tts_service_test.dart' show FakeTts;

void main() {
  late DateTime now;
  late int elapsedUs;
  late FakeTts engine;
  late SafetyTtsService speech;
  late List<Map<String, Object?>> events;
  setUp(() {
    now = DateTime.utc(2026, 11, 23);
    elapsedUs = 0;
    events = [];
    engine = FakeTts();
    speech = SafetyTtsService(
      tts: engine,
      clock: () => now,
      diagnostics: SafetyDiagnostics(
        monotonicUs: () => elapsedUs,
        sink: events.add,
      ),
    );
  });

  void advance(int ms) {
    now = now.add(Duration(milliseconds: ms));
    elapsedUs += ms * 1000;
  }

  Map<String, Object> person({double x = 40, double confidence = .9}) => {
    'class_id': 3,
    'class_name': 'Person',
    'confidence': confidence,
    'bbox': [x, 10, x + 8, 80],
  };
  Map<String, Object> metric(Map<String, Object> object) => {
    ...object,
    'distance_m': .8,
    'distance_reliable': true,
    'distance_confidence': .95,
    'distance_source': 'sensor_metric',
    'distance_age_ms': 0,
  };
  List<SafetyAlert> frame(
    List<Map<String, Object>> objects, {
    double age = 0,
    bool depth = false,
  }) => speech.onDetections(
    detections: objects,
    imageWidth: 100,
    imageHeight: 100,
    frameAgeMs: age,
    allowReliableDepth: depth,
  );
  List<SafetyAlert> confirm(
    List<Map<String, Object>> objects, {
    bool depth = false,
  }) {
    frame(objects, depth: depth);
    advance(200);
    return frame(objects, depth: depth);
  }

  SafetyAlert alert(String key, WarningPriority priority) => SafetyAlert(
    key: key,
    text: key,
    priority: priority.value,
    observedAt: now,
  );
  void scenario(String name, Future<void> Function(WidgetTester) run) {
    testWidgets(name, (tester) async {
      try {
        await run(tester);
      } finally {
        await speech.dispose();
        await tester.pump();
      }
    });
  }

  scenario('1 central ROD Person creates P1 and speaks a complete phrase', (
    tester,
  ) async {
    expect(YoloPostprocessor.classNames[3], 'Person');
    final alerts = confirm([person()]);
    expect(alerts.single.priority, WarningPriority.p1.value);
    await tester.pump();
    expect(engine.spoken, ['Впереди человек']);
    expect(speech.state, SafetyTtsState.speaking);
    advance(700);
    engine.complete();
    await tester.pump();
    expect(speech.state, SafetyTtsState.idle);
    expect(events.where((e) => e['event'] == 'TTS_COMPLETED'), hasLength(1));
    expect(engine.stops, 0);
  });

  scenario('a staircase whose box jumps is spoken once per cooldown', (
    tester,
  ) async {
    Map<String, Object> stairs(double x) => {
      'class_name': 'Stairs',
      'confidence': .9,
      'bbox': [x, 10, x + 10, 80],
    };
    // Ten seconds in front of one staircase; every second its box jumps to a
    // place the tracker cannot follow (two results each, then a miss).
    for (var second = 0; second < 10; second++) {
      final x = second.isEven ? 37.0 : 53.0;
      for (final objects in [
        [stairs(x)],
        [stairs(x)],
        <Map<String, Object>>[],
      ]) {
        advance(330);
        frame(objects);
        await tester.pump();
        if (speech.state == SafetyTtsState.speaking) {
          engine.complete();
          await tester.pump();
        }
      }
    }
    expect(engine.spoken, ['Впереди лестница']);
    advance(3000); // the 12 s cooldown is over, the stairs are still there
    confirm([stairs(40)]);
    await tester.pump();
    expect(engine.spoken, ['Впереди лестница', 'Впереди лестница']);
  });

  scenario('approaching person is announced again within its cooldown', (
    tester,
  ) async {
    Map<String, Object> grown(double size) => {
      'class_id': 3,
      'class_name': 'Person',
      'confidence': .9,
      'bbox': [50 - size / 2, 90 - size * 2, 50 + size / 2, 90],
    };
    confirm([grown(10)]);
    await tester.pump();
    expect(engine.spoken, ['Впереди человек']);
    engine.complete();
    await tester.pump();
    // Same size: cooldown holds, nothing is repeated.
    for (var i = 0; i < 3; i++) {
      advance(300);
      frame([grown(10)]);
    }
    await tester.pump();
    expect(engine.spoken, ['Впереди человек']);
    // The box grows steadily: one more, short announcement.
    for (final size in const <double>[11, 12.5, 14, 15.5, 17]) {
      advance(300);
      frame([grown(size)]);
      await tester.pump();
    }
    expect(engine.spoken, ['Впереди человек', 'Впереди человек, приближается']);
    engine.complete();
    await tester.pump();
    for (final size in const <double>[18, 19, 20]) {
      advance(300);
      frame([grown(size)]);
      await tester.pump();
    }
    expect(engine.spoken, hasLength(2));
  });

  scenario('2 and 15 new central track bypasses another person cooldown', (
    tester,
  ) async {
    final first = confirm([person(x: 36)]).single;
    await tester.pump();
    engine.complete();
    await tester.pump();
    // Nonoverlapping central box cannot inherit the preceding track.
    frame([person(x: 54)]);
    advance(200);
    final second = frame([person(x: 54)]).single;
    await tester.pump();
    expect(second.cooldownKeys, isNot(first.cooldownKeys));
    expect(engine.spoken, ['Впереди человек', 'Впереди человек']);
  });

  scenario(
    '3 full one-frame dropout preserves confirmed track without a repeat',
    (tester) async {
      final before = confirm([person()]).single;
      await tester.pump();
      engine.complete();
      await tester.pump();
      advance(200);
      expect(frame([]), isEmpty);
      advance(200);
      final after = frame([person()]).single;
      expect(after.cooldownKeys, before.cooldownKeys);
      await tester.pump();
      expect(engine.spoken, hasLength(1));
    },
  );

  scenario('4 five central people yield one grouped warning', (tester) async {
    final people = List.generate(5, (i) => person(x: 35 + i * 5.0));
    final alerts = confirm(people);
    expect(alerts, hasLength(1));
    expect(alerts.single.cooldownKeys, hasLength(5));
    await tester.pump();
    expect(engine.spoken, ['Впереди группа людей']);
  });

  scenario('5 central person ranks above a side car regardless of class name', (
    tester,
  ) async {
    final car = <String, Object>{
      'class_name': 'Car',
      'confidence': .99,
      'bbox': [1, 10, 20, 90],
    };
    final alerts = confirm([car, person()]);
    expect(alerts.first.text, 'Впереди человек');
    expect(alerts.map((a) => a.priority), [3, 2]);
    await tester.pump();
    expect(engine.spoken.first, 'Впереди человек');
  });

  scenario('6 P0 preempts P2 only after stop confirms native silence', (
    tester,
  ) async {
    speech.onFrame([alert('nearby', WarningPriority.p2)]);
    await tester.pump();
    engine.stopGate = Completer<void>();
    speech.onFrame([alert('immediate', WarningPriority.p0)]);
    await tester.pump();
    expect(speech.state, SafetyTtsState.interrupting);
    expect(engine.spoken, ['nearby']);
    engine.stopGate!.complete();
    engine.stopGate = null;
    await tester.pump();
    expect(engine.spoken, ['nearby', 'immediate']);
    expect(engine.maxActive, 1);
  });

  scenario('7 and 11 P2 and a VLM reply cannot interrupt P0', (tester) async {
    speech.onFrame([alert('immediate', WarningPriority.p0)]);
    await tester.pump();
    speech.onFrame([
      alert('immediate', WarningPriority.p0),
      alert('nearby', WarningPriority.p2),
    ]);
    final vlm = speech.speakMessage('На снимке видна улица', owner: Object());
    await tester.pump();
    expect(engine.stops, 0);
    expect(engine.spoken, ['immediate']);
    engine.complete();
    await tester.pump();
    engine.complete();
    await tester.pump();
    await vlm;
    expect(engine.spoken[1], 'На снимке видна улица');
  });

  scenario(
    '8 started phrase survives an expired observation and wording changes',
    (tester) async {
      confirm([person()]);
      await tester.pump();
      advance(2000);
      frame([]);
      await tester.pump(const Duration(seconds: 2));
      expect(engine.stops, 0);
      expect(speech.currentText, 'Впереди человек');
      engine.complete();
      await tester.pump();
      expect(events.any((e) => e['event'] == 'WARNING_SPOKEN'), isTrue);
    },
  );

  scenario('9 identical detections do not produce endless speech', (
    tester,
  ) async {
    confirm([person()]);
    await tester.pump();
    engine.complete();
    await tester.pump();
    for (var i = 0; i < 12; i++) {
      advance(200);
      frame([person()]);
      await tester.pump();
    }
    expect(engine.spoken, hasLength(1));
    expect(
      events.any(
        (e) => e['event'] == 'WARNING_SUPPRESSED' && e['reason'] == 'COOLDOWN',
      ),
      isTrue,
    );
  });

  scenario(
    '10 fifteen objects do not hide an individual P0 behind a group or queue bound',
    (tester) async {
      final objects = <Map<String, Object>>[
        for (var i = 0; i < 14; i++) person(x: (i * 6).toDouble()),
        metric({
          'class_name': 'Manhole',
          'confidence': .9,
          'bbox': [40, 70, 60, 95],
        }),
      ];
      final alerts = confirm(objects, depth: true);
      expect(alerts.first.priority, 4);
      expect(alerts.first.text, 'Впереди люк');
      await tester.pump();
      expect(engine.spoken.first, 'Впереди люк');
      // A single urgent person also stays separate from the other people.
      final urgentPerson = metric(person(x: 45));
      advance(200);
      frame([...objects, urgentPerson], depth: true);
      advance(200);
      final mixed = frame([...objects, urgentPerson], depth: true);
      expect(mixed.where((a) => a.priority == 4), hasLength(2));
    },
  );

  scenario(
    '12 failed stop recovers after a later confirmed stop without audio overlap',
    (tester) async {
      speech.onFrame([alert('nearby', WarningPriority.p2)]);
      await tester.pump();
      engine.stopResult = 0;
      speech.onFrame([alert('immediate', WarningPriority.p0)]);
      await tester.pump();
      expect(speech.state, SafetyTtsState.error);
      expect(engine.spoken, ['nearby']);
      engine.stopResult = 1;
      advance(2000);
      await tester.pump(const Duration(seconds: 2));
      speech.onFrame([alert('recovered', WarningPriority.p0)]);
      await tester.pump();
      expect(engine.spoken.last, 'recovered');
      expect(engine.maxActive, 1);
    },
  );

  scenario(
    'a thrown stop error blocks overlap and recovers on confirmed silence',
    (tester) async {
      speech.onFrame([alert('nearby', WarningPriority.p2)]);
      await tester.pump();
      engine.stopError = StateError('native stop failed');
      speech.onFrame([alert('immediate', WarningPriority.p0)]);
      await tester.pump();
      expect(speech.state, SafetyTtsState.error);
      expect(engine.spoken, ['nearby']);
      expect(
        events.any(
          (e) => e['event'] == 'TTS_ERROR' && e['reason'] == 'STOP_FAILED',
        ),
        isTrue,
      );
      engine.stopError = null;
      await speech.recoverAudio();
      await tester.pump();
      expect(engine.spoken.last, 'immediate');
      expect(engine.maxActive, 1);
      final stops = engine.stops;
      advance(2100);
      await tester.pump(const Duration(milliseconds: 2100));
      expect(
        engine.stops,
        stops,
        reason: 'cancelled recovery must not stop recovered speech',
      );
    },
  );

  scenario('expired metric depth downgrades P0 during microphone handoff', (
    tester,
  ) async {
    final release = Completer<void>();
    speech.onSpeakingChanged = (speaking) async {
      if (speaking) await release.future;
    };
    final alerts = confirm([metric(person())], depth: true);
    expect(alerts.single.priority, WarningPriority.p0.value);
    await tester.pump();
    advance(1100);
    release.complete();
    await tester.pump();
    expect(engine.spoken, ['Впереди человек']);
    expect(
      events.lastWhere((e) => e['event'] == 'TTS_STARTED')['priority'],
      'P1',
    );
  });

  scenario(
    '13 concurrent manual requests let the active phrase finish and keep latest queued reply',
    (tester) async {
      final first = speech.speakMessage('Первая полная фраза');
      await tester.pump();
      final old = speech.speakMessage('Устаревшая фраза');
      final latest = speech.speakMessage('Последняя полная фраза');
      await old;
      await tester.pump();
      expect(engine.spoken, ['Первая полная фраза']);
      expect(engine.stops, 0);
      engine.complete();
      await tester.pump();
      await first;
      expect(engine.spoken.last, 'Последняя полная фраза');
      engine.complete();
      await tester.pump();
      await latest;
      expect(engine.maxActive, 1);
    },
  );

  scenario('14 stale frame creates no current warning and records its reason', (
    tester,
  ) async {
    confirm([person()]);
    frame([person()], age: 1600);
    await tester.pump();
    expect(engine.spoken, isEmpty);
    expect(events.any((e) => e['reason'] == 'STALE_FRAME'), isTrue);
  });

  scenario(
    '16 alternating detections and late completion cannot corrupt the next utterance',
    (tester) async {
      engine.resolveSpeakOnStop = false;
      speech.onFrame([alert('one', WarningPriority.p2)]);
      await tester.pump();
      final oldNative = engine.requests.first;
      speech.onFrame([alert('two', WarningPriority.p0)]);
      await tester.pump();
      for (var i = 0; i < 20; i++) {
        speech.onFrame(i.isEven ? [] : [alert('three', WarningPriority.p0)]);
      }
      oldNative.complete(1);
      await tester.pump();
      expect(engine.spoken, ['one', 'two']);
      engine.complete();
      await tester.pump();
      expect(engine.spoken.last, 'three');
      expect(engine.maxActive, 1);
    },
  );

  scenario('17 low confidence and untrusted depth cannot issue P0', (
    tester,
  ) async {
    expect(confirm([metric(person(confidence: .12))], depth: true), isEmpty);
    expect(confirm([person()]).single.priority, 3);
    expect(events.any((e) => e['reason'] == 'LOW_CONFIDENCE'), isTrue);
    await tester.pump();
    expect(engine.spoken.single, 'Впереди человек');
  });

  scenario(
    '18 absent completion times out, stops native speech and releases the queue',
    (tester) async {
      speech.onFrame([alert('hung', WarningPriority.p1)]);
      await tester.pump();
      advance(8100);
      await tester.pump(const Duration(milliseconds: 8100));
      expect(speech.isSpeaking, isFalse);
      expect(events.any((e) => e['reason'] == 'COMPLETION_TIMEOUT'), isTrue);
      final next = speech.speakMessage('Следующая фраза');
      await tester.pump();
      expect(engine.spoken.last, 'Следующая фраза');
      engine.complete();
      await tester.pump();
      await next;
    },
  );

  scenario(
    'synthetic camera and YOLO tensor approach replay produces ordered diagnostics and separate latency stages',
    (tester) async {
      final pixels = Uint8List(100 * 100 * 3 ~/ 2)
        ..fillRange(0, 100 * 100 * 3 ~/ 2, 128);
      final geometry = prepareYoloInputFromNv21(
        nv21: pixels,
        width: 100,
        height: 100,
        rowStride: 100,
        rotation: 0,
      );
      List<Map<String, Object>> detect(double h) {
        final tensor = Float32List(29 * 2100);
        tensor[0] = .5;
        tensor[2100] = .5;
        tensor[4200] = .3;
        tensor[6300] = h;
        tensor[7 * 2100] = .9;
        return YoloPostprocessor.decodeFromFloat32(tensor, [
          1,
          29,
          2100,
        ], geometry).map((d) => d.cast<String, Object>()).toList();
      }

      frame(detect(.4));
      advance(200);
      frame(detect(.45));
      advance(30);
      await tester.pump();
      advance(900);
      engine.complete();
      await tester.pump();
      advance(200);
      frame([]);
      advance(200);
      frame(detect(.5));
      await tester.pump();
      expect(engine.spoken, ['Впереди человек']);
      final names = events.map((e) => e['event']).toList();
      var previous = -1;
      for (final name in [
        'DETECTION_RECEIVED',
        'TRACK_CONFIRMED',
        'RISK_EVALUATED',
        'WARNING_CREATED',
        'TTS_ENQUEUED',
        'TTS_STARTED',
        'TTS_COMPLETED',
        'WARNING_SPOKEN',
      ]) {
        final index = names.indexOf(name, previous + 1);
        expect(index, greaterThan(previous));
        previous = index;
      }
      final start = events.firstWhere((e) => e['event'] == 'TTS_STARTED');
      expect(
        events.firstWhere(
          (e) => e['event'] == 'WARNING_CREATED',
        )['detection_to_decision_ms'],
        200,
      );
      expect(
        events.firstWhere(
          (e) => e['event'] == 'TTS_ENQUEUED',
        )['decision_to_enqueue_ms'],
        0,
      );
      expect(start['enqueue_to_start_ms'], 30);
      expect(
        events.firstWhere(
          (e) => e['event'] == 'TTS_COMPLETED',
        )['start_to_completion_ms'],
        900,
      );
      if (const bool.fromEnvironment('TZ12_WRITE_REPLAY')) {
        File(
          'docs/tz12_person_replay.json',
        ).writeAsStringSync(const JsonEncoder.withIndent('  ').convert(events));
      }
    },
  );
}
