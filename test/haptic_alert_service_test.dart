import 'package:flutter_test/flutter_test.dart';
import 'package:navisense/services/haptic_alert_service.dart';
import 'package:navisense/services/safety_diagnostics.dart';
import 'package:navisense/services/safety_service.dart';

SafetyAlert alert(String key, WarningPriority priority) => SafetyAlert(
  key: key,
  text: key,
  side: key.split(':').last,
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
      vibrate: (pattern) async {
        played.add(pattern.timings);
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

  test('vibration is on the side the warning names', () {
    // Stairs, manholes and detailed groups keep their side out of the key.
    const boxes = {
      HapticPattern.left: ('Слева', [10.0, 130.0]),
      HapticPattern.right: ('Справа', [490.0, 610.0]),
    };
    for (final detail in WarningDetail.values) {
      for (final name in ['Stairs', 'Manhole', 'Car', 'Electrical pole']) {
        for (final MapEntry(key: pattern, value: (word, lefts))
            in boxes.entries) {
          for (final count in [1, 2]) {
            final scene = SafetyService(clock: () => now)..detail = detail;
            var alerts = const <SafetyAlert>[];
            for (var i = 0; i < 4; i++) {
              now = now.add(const Duration(milliseconds: 300));
              alerts = scene.evaluate(
                detections: [
                  for (final x in lefts.take(count))
                    {
                      'class_name': name,
                      'confidence': .9,
                      'bbox': [x, 300.0, x + 100, 600.0],
                    },
                ],
                imageWidth: 720,
                imageHeight: 1280,
              );
            }
            final reason = '${detail.name} $count $name $word';
            expect(alerts, isNotEmpty, reason: reason);
            for (final alert in alerts) {
              expect(alert.text, startsWith(word), reason: reason);
              expect(
                HapticAlertService.patternFor(alert),
                pattern,
                reason: reason,
              );
            }
          }
        }
      }
    }
  });

  test('a group on both sides is felt as ahead, like its words', () {
    final scene = SafetyService(clock: () => now)
      ..detail = WarningDetail.detailed;
    var alerts = const <SafetyAlert>[];
    for (var i = 0; i < 4; i++) {
      now = now.add(const Duration(milliseconds: 300));
      alerts = scene.evaluate(
        detections: [
          for (final x in [10.0, 610.0])
            {
              'class_name': 'Car',
              'confidence': .9,
              'bbox': [x, 300.0, x + 100, 600.0],
            },
        ],
        imageWidth: 720,
        imageHeight: 1280,
      );
    }
    expect(alerts.single.text, 'Впереди несколько автомобилей');
    expect(HapticAlertService.patternFor(alerts.single), HapticPattern.center);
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
