import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:yolo_live_detection/services/beta_diagnostics.dart';
import 'package:yolo_live_detection/services/field_event_log.dart';

void main() {
  test('warnings are deduplicated and false alarms attach to them', () {
    var now = DateTime(2026);
    final log = FieldEventLog(clock: () => now);
    log.warning('pole:center', 3, mode: 'offline');
    now = now.add(const Duration(seconds: 2));
    log.warning('pole:center', 3, mode: 'offline'); // same obstacle, deduped
    expect(log.count(FieldEventType.warning), 1);

    expect(log.markFalseAlarm(), isTrue);
    expect(log.events.last['key'], 'pole:center');

    now = now.add(const Duration(minutes: 1));
    expect(log.markFalseAlarm(), isFalse); // nothing recent to blame
    log.markMissedObstacle(mode: 'offline');

    expect(log.summary, containsPair('warnings', 1));
    expect(log.summary, containsPair('false_alarms', 2));
    expect(log.summary, containsPair('missed_obstacles', 1));
    expect(log.summary, containsPair('false_alarm_ratio', 2.0));
  });

  test('log is bounded and keeps only safe identifiers', () {
    final log = FieldEventLog();
    for (var i = 0; i < FieldEventLog.maxEvents + 50; i++) {
      log.add(FieldEventType.cameraBlind);
    }
    expect(log.events, hasLength(FieldEventLog.maxEvents));
    expect(log.count(FieldEventType.cameraBlind), FieldEventLog.maxEvents + 50);

    log.add(FieldEventType.warning, key: 'bad\nkey {"x":1}');
    expect(log.events.last.containsKey('key'), isFalse);
  });

  test('beta report carries field events and stays small', () {
    final beta = BetaDiagnostics();
    for (var i = 0; i < 1000; i++) {
      beta.field.add(FieldEventType.warning, key: 'car:left', priority: 2);
    }
    final json = beta.exportJson();
    final decoded = jsonDecode(json) as Map<String, dynamic>;
    expect(
      decoded['field_events']['events'],
      hasLength(FieldEventLog.maxEvents),
    );
    // Native share rejects reports above 128 KiB.
    expect(utf8.encode(json).length, lessThan(131072));
  });
}
