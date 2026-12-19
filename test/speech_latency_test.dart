import 'dart:async';

import 'package:flutter_test/flutter_test.dart';
import 'package:navisense/services/safety_diagnostics.dart';
import 'package:navisense/services/safety_tts_service.dart';

import 'safety_tts_service_test.dart' show FakeTts;

/// Each spoken warning reports where its confirmation-to-start time went:
/// waiting for an earlier phrase, releasing the microphone, engine start.
void main() {
  late FakeTts native;
  late SafetyTtsService service;
  late DateTime now;
  final timings = <String, Map<String, double>>{};
  setUp(() {
    native = FakeTts();
    now = DateTime(2026);
    timings.clear();
    service = SafetyTtsService(
      tts: native,
      clock: () => now,
      diagnostics: SafetyDiagnostics(
        monotonicUs: () => now.difference(DateTime(2026)).inMicroseconds,
        sink: (_) {},
      ),
    )..onAlertSpoken = (alert, timing) => timings[alert.key] = timing;
  });
  // Disposed inside each test: its expiry timer must not outlive the test.
  Future<void> finish(WidgetTester tester) async {
    await service.dispose();
    await tester.pump();
  }

  SafetyAlert alert(String key, int priority) =>
      SafetyAlert(key: key, text: key, priority: priority, observedAt: now);

  testWidgets('a slow microphone release shows up as handoff', (tester) async {
    final release = Completer<void>();
    service.onSpeakingChanged = (speaking) =>
        speaking ? release.future : Future.value();
    service.onFrame([alert('stairs:track:1', 3)]);
    await tester.pump();
    expect(native.spoken, isEmpty);
    now = now.add(const Duration(milliseconds: 180));
    release.complete();
    await tester.pump();
    expect(native.spoken, ['stairs:track:1']);
    expect(timings['stairs:track:1'], {
      'confirmed_to_start_ms': 180.0,
      'wait_ms': 0.0,
      'handoff_ms': 180.0,
      'native_start_ms': 0.0,
    });
    native.complete();
    await tester.pump();
    await finish(tester);
  });

  testWidgets('a warning behind another phrase shows up as wait', (
    tester,
  ) async {
    service.onFrame([alert('person:left', 2)]);
    await tester.pump();
    now = now.add(const Duration(milliseconds: 100));
    service.onFrame([alert('person:left', 2), alert('car:right', 2)]);
    await tester.pump();
    expect(native.spoken, ['person:left']);
    now = now.add(const Duration(milliseconds: 300));
    native.complete();
    await tester.pump();
    expect(native.spoken, ['person:left', 'car:right']);
    // The microphone stays released between back-to-back phrases.
    expect(timings['car:right'], {
      'confirmed_to_start_ms': 300.0,
      'wait_ms': 300.0,
      'handoff_ms': 0.0,
      'native_start_ms': 0.0,
    });
    native.complete();
    await tester.pump();
    await finish(tester);
  });
}
