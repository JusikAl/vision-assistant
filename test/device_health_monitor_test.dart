import 'package:flutter_test/flutter_test.dart';
import 'package:navisense/services/device_health_monitor.dart';

void main() {
  test('throttle policy slows detection with heat and low battery', () {
    int interval(DeviceHealth h) => ThrottlePolicy.minFrameIntervalMs(h);
    expect(
      interval(const DeviceHealth(thermalStatus: 0, batteryPercent: 80)),
      0,
    );
    expect(interval(const DeviceHealth(thermalStatus: 2)), 120);
    expect(interval(const DeviceHealth(thermalStatus: 3)), 200);
    expect(interval(const DeviceHealth(thermalStatus: 5)), 333);
    expect(
      interval(const DeviceHealth(thermalStatus: 0, batteryPercent: 10)),
      150,
    );
    expect(
      interval(
        const DeviceHealth(
          thermalStatus: 0,
          batteryPercent: 10,
          charging: true,
        ),
      ),
      0,
    );
    expect(
      interval(const DeviceHealth(thermalStatus: 0, powerSave: true)),
      100,
    );
  });

  test('battery temperature is the fallback without a thermal API', () {
    expect(
      ThrottlePolicy.heatOf(const DeviceHealth(batteryCelsius: 35)),
      HeatLevel.normal,
    );
    expect(
      ThrottlePolicy.heatOf(const DeviceHealth(batteryCelsius: 45)),
      HeatLevel.hot,
    );
    expect(
      ThrottlePolicy.heatOf(const DeviceHealth(batteryCelsius: 48)),
      HeatLevel.critical,
    );
  });

  test('a hot battery counts when Android keeps reporting no heat', () {
    // CPH2727, 2026-12-20: status 0 at any temperature.
    HeatLevel heat(int status, double celsius) => ThrottlePolicy.heatOf(
      DeviceHealth(thermalStatus: status, batteryCelsius: celsius),
    );
    expect(heat(0, 40.9), HeatLevel.normal);
    expect(heat(0, 41), HeatLevel.warm);
    expect(heat(0, 44), HeatLevel.hot);
    expect(heat(0, 47), HeatLevel.critical);
    // The higher of the two wins.
    expect(heat(3, 30), HeatLevel.hot);
    expect(heat(2, 45), HeatLevel.hot);
  });

  test('a battery at the limit does not repeat the warning', () {
    final events = <DeviceHealthEvent>[];
    final monitor = DeviceHealthMonitor(
      onEvent: events.add,
      read: () async => null,
    );
    final seen = <(HeatLevel, int)>[];
    monitor.onReading = (_) =>
        seen.add((monitor.heat, monitor.minFrameIntervalMs));
    for (final celsius in [43.9, 44.0, 43.9, 44.1, 43.1, 42.9, 44.0]) {
      monitor.accept(DeviceHealth(thermalStatus: 0, batteryCelsius: celsius));
    }
    expect(events, [
      DeviceHealthEvent.overheating,
      // 42.9 left the level, so the next 44.0 is a new warning.
      DeviceHealthEvent.overheating,
    ]);
    // The reading callback sees the level of its own reading.
    expect(seen, [
      (HeatLevel.warm, 120),
      for (var i = 0; i < 4; i++) (HeatLevel.hot, 200),
      (HeatLevel.warm, 120),
      (HeatLevel.hot, 200),
    ]);
    monitor.accept(const DeviceHealth(thermalStatus: 0, batteryCelsius: 39.9));
    expect(events.last, DeviceHealthEvent.cooledDown);
    expect(monitor.minFrameIntervalMs, 0);
  });

  test('announces rising heat and low battery once', () {
    final events = <DeviceHealthEvent>[];
    final monitor = DeviceHealthMonitor(
      onEvent: events.add,
      read: () async => null,
    );
    monitor.accept(const DeviceHealth(thermalStatus: 1, batteryPercent: 50));
    monitor.accept(const DeviceHealth(thermalStatus: 3, batteryPercent: 50));
    monitor.accept(const DeviceHealth(thermalStatus: 4, batteryPercent: 14));
    monitor.accept(const DeviceHealth(thermalStatus: 4, batteryPercent: 13));
    monitor.accept(const DeviceHealth(thermalStatus: 0, batteryPercent: 13));
    expect(events, [
      DeviceHealthEvent.overheating,
      DeviceHealthEvent.criticalHeat,
      DeviceHealthEvent.lowBattery,
      DeviceHealthEvent.cooledDown,
    ]);
    expect(monitor.minFrameIntervalMs, 150);
  });

  test('estimates drain rate and remaining hours', () {
    var now = DateTime(2026);
    final monitor = DeviceHealthMonitor(
      onEvent: (_) {},
      read: () async => null,
      clock: () => now,
    );
    monitor.accept(const DeviceHealth(batteryPercent: 90));
    expect(monitor.drainPercentPerHour, isNull);
    now = now.add(const Duration(minutes: 30));
    monitor.accept(const DeviceHealth(batteryPercent: 80));
    expect(monitor.drainPercentPerHour, closeTo(20, 0.01));
    expect(monitor.estimatedHoursLeft, closeTo(4, 0.01));
    monitor.accept(const DeviceHealth(batteryPercent: 80, charging: true));
    expect(monitor.drainPercentPerHour, isNull);
  });

  test('parses the native map', () {
    final h = DeviceHealth.fromMap({
      'thermal_status': 2,
      'battery_percent': 42,
      'charging': true,
      'battery_celsius': 38.5,
      'power_save': false,
    });
    expect(h.thermalStatus, 2);
    expect(h.batteryPercent, 42);
    expect(h.charging, isTrue);
    expect(h.batteryCelsius, 38.5);
  });
}
