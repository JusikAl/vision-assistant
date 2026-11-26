import 'dart:convert';

import 'package:flutter/foundation.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:yolo_live_detection/services/safety_diagnostics.dart';

void main() {
  test('quiet diagnostics retains errors and spoken P0/P1 only', () {
    final logs = <String>[];
    final previous = debugPrint;
    debugPrint = (String? message, {int? wrapWidth}) => logs.add(message ?? '');
    addTearDown(() => debugPrint = previous);
    final diagnostics = SafetyDiagnostics(verbose: false);
    for (var i = 0; i < 100; i++) {
      diagnostics.emit('WARNING_SUPPRESSED', reason: 'COOLDOWN');
      diagnostics.trace('per-frame metrics');
    }
    for (final priority in ['P0', 'P1', 'P2', 'P3']) {
      diagnostics.emit(
        'WARNING_SPOKEN',
        reason: 'NATIVE_COMPLETION',
        data: {'priority': priority},
      );
    }
    diagnostics.emit('TTS_ERROR', reason: 'SPEECH_FAILED');
    expect(logs.map((s) => jsonDecode(s)['event']), [
      'WARNING_SPOKEN',
      'WARNING_SPOKEN',
      'TTS_ERROR',
    ]);
  });
  test(
    'explicit diagnostic sink receives full events with quiet production logs',
    () {
      final events = <Map<String, Object?>>[];
      final diagnostics = SafetyDiagnostics(
        verbose: false,
        sink: events.add,
        monotonicUs: () => 42,
      );
      diagnostics.emit('WARNING_SUPPRESSED', reason: 'COOLDOWN');
      expect(events.single['monotonic_us'], 42);
      expect(events.single['reason'], 'COOLDOWN');
    },
  );
}
