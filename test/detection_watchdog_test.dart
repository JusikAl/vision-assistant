import 'package:fake_async/fake_async.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:yolo_live_detection/services/detection_watchdog.dart';

void main() {
  test('reports a stall once, reminds, and reports recovery', () {
    fakeAsync((async) {
      final events = <WatchdogEvent>[];
      final watchdog = DetectionWatchdog(
        onEvent: events.add,
        clock: () => async.getClock(DateTime(2026)).now(),
      );
      watchdog.start();
      async.elapse(const Duration(seconds: 3));
      watchdog.resultReceived();
      async.elapse(const Duration(seconds: 3));
      expect(events, isEmpty); // results keep arriving

      async.elapse(const Duration(seconds: 2));
      expect(events, [WatchdogEvent.stalled]);
      async.elapse(const Duration(seconds: 10));
      expect(events, [WatchdogEvent.stalled]); // no spam
      async.elapse(const Duration(seconds: 6));
      expect(events, [WatchdogEvent.stalled, WatchdogEvent.stillStalled]);

      watchdog.resultReceived();
      expect(events.last, WatchdogEvent.recovered);
      expect(watchdog.isStalled, isFalse);
      watchdog.dispose();
    });
  });

  test('stopped watchdog stays silent', () {
    fakeAsync((async) {
      final events = <WatchdogEvent>[];
      final watchdog = DetectionWatchdog(
        onEvent: events.add,
        clock: () => async.getClock(DateTime(2026)).now(),
      );
      watchdog.start();
      watchdog.stop();
      async.elapse(const Duration(minutes: 1));
      expect(events, isEmpty);
      expect(watchdog.isRunning, isFalse);
    });
  });

  test('stall message is spoken Russian', () {
    expect(
      DetectionWatchdog.messageFor(WatchdogEvent.stalled),
      contains('не отвечает'),
    );
    expect(
      DetectionWatchdog.messageFor(WatchdogEvent.recovered),
      contains('снова'),
    );
  });
}
