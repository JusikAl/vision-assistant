import 'package:flutter_test/flutter_test.dart';
import 'package:yolo_live_detection/services/haptic_alert_service.dart';
import 'package:yolo_live_detection/services/safety_diagnostics.dart';
import 'package:yolo_live_detection/services/safety_service.dart';

SafetyAlert alert(String key, WarningPriority priority) => SafetyAlert(
  key: key,
  text: key,
  priority: priority.value,
  observedAt: DateTime(2026),
);

void main() {
  late DateTime now;
  late List<List<int>> played;
  late HapticAlertService haptics;

  setUp(() {
    now = DateTime(2026);
    played = [];
    haptics = HapticAlertService(
      clock: () => now,
      vibrate: (timings) async {
        played.add(timings);
        return true;
      },
    );
  });

  test('pattern encodes urgency and side', () {
    HapticPattern? of(String key, WarningPriority p) =>
        HapticAlertService.patternFor(alert(key, p));
    expect(of('pole:center', WarningPriority.p0), HapticPattern.danger);
    expect(of('pole:center', WarningPriority.p1), HapticPattern.center);
    expect(of('car:left', WarningPriority.p2), HapticPattern.left);
    expect(of('car:right', WarningPriority.p2), HapticPattern.right);
    expect(of('bench:left', WarningPriority.p3), isNull);
  });

  test('patterns are distinguishable by pulse count', () {
    int pulses(HapticPattern p) => p.timings.length ~/ 2;
    expect(pulses(HapticPattern.left), 2);
    expect(pulses(HapticPattern.right), 3);
    expect(pulses(HapticPattern.center), 1);
    expect(pulses(HapticPattern.danger), greaterThan(3));
  });

  test('highest priority wins; a persistent obstacle is not repeated', () {
    haptics.onAlerts([
      alert('car:left', WarningPriority.p2),
      alert('pole:center', WarningPriority.p1),
    ]);
    expect(haptics.lastPattern, HapticPattern.center);
    expect(played, hasLength(1));

    now = now.add(const Duration(seconds: 2));
    haptics.onAlerts([alert('pole:center', WarningPriority.p1)]);
    expect(played, hasLength(1)); // cooldown

    now = now.add(HapticAlertService.cooldownFor(WarningPriority.p1.value));
    haptics.onAlerts([alert('pole:center', WarningPriority.p1)]);
    expect(played, hasLength(2));
  });

  test('patterns never overlap except for danger', () {
    haptics.onAlerts([alert('car:left', WarningPriority.p2)]);
    now = now.add(const Duration(milliseconds: 300));
    haptics.onAlerts([alert('car:right', WarningPriority.p2)]);
    expect(played, hasLength(1));
    haptics.onAlerts([alert('pole:center', WarningPriority.p0)]);
    expect(haptics.lastPattern, HapticPattern.danger);
  });

  test('disabled service is silent', () {
    haptics.enabled = false;
    haptics.onAlerts([alert('pole:center', WarningPriority.p0)]);
    haptics.signal(HapticPattern.systemWarning);
    expect(played, isEmpty);
  });
}
