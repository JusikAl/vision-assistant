import 'dart:async';
import 'dart:math' as math;

import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';

/// One reading from the native `navisense/device` channel.
class DeviceHealth {
  const DeviceHealth({
    this.thermalStatus = -1,
    this.batteryPercent,
    this.charging = false,
    this.batteryCelsius,
    this.powerSave = false,
  });

  factory DeviceHealth.fromMap(Map<dynamic, dynamic> map) => DeviceHealth(
    thermalStatus: (map['thermal_status'] as num?)?.toInt() ?? -1,
    batteryPercent: (map['battery_percent'] as num?)?.toInt(),
    charging: map['charging'] == true,
    batteryCelsius: (map['battery_celsius'] as num?)?.toDouble(),
    powerSave: map['power_save'] == true,
  );

  /// Android PowerManager.THERMAL_STATUS_*: 0 none, 1 light, 2 moderate,
  /// 3 severe, 4 critical, 5 emergency, 6 shutdown; -1 unknown (API < 29).
  final int thermalStatus;
  final int? batteryPercent;
  final bool charging;
  final double? batteryCelsius;
  final bool powerSave;
}

enum HeatLevel { normal, warm, hot, critical }

/// Pure policy: how much to slow detection for a given device state.
/// Slower detection beats an overheated phone that shuts the app down.
class ThrottlePolicy {
  /// The higher of what Android reports and what the battery shows. Some
  /// phones never fill in the thermal status: the CPH2727 kept reporting 0
  /// ("ThermalHAL not initialized properly") while the system had already
  /// lowered its CPU clocks (2026-12-20).
  ///
  /// [before] is the level of the previous reading, see [_batteryHeat].
  static HeatLevel heatOf(
    DeviceHealth h, {
    HeatLevel before = HeatLevel.normal,
  }) {
    final status = switch (h.thermalStatus) {
      >= 4 => HeatLevel.critical,
      3 => HeatLevel.hot,
      2 => HeatLevel.warm,
      _ => HeatLevel.normal,
    };
    final battery = _batteryHeat(h.batteryCelsius, before);
    return battery.index > status.index ? battery : status;
  }

  /// A level is left only [_coolDown] degrees below the temperature that
  /// started it: a battery hovering at the limit must not repeat the spoken
  /// warning on every reading.
  static HeatLevel _batteryHeat(double? celsius, HeatLevel before) {
    if (celsius == null) return HeatLevel.normal;
    bool reached(HeatLevel level, double limit) =>
        celsius >= (before.index >= level.index ? limit - _coolDown : limit);
    if (reached(HeatLevel.critical, 47)) return HeatLevel.critical;
    if (reached(HeatLevel.hot, 44)) return HeatLevel.hot;
    if (reached(HeatLevel.warm, 41)) return HeatLevel.warm;
    return HeatLevel.normal;
  }

  static const _coolDown = 1.0;

  static bool lowBattery(DeviceHealth h) =>
      !h.charging && (h.batteryPercent ?? 100) <= 15;

  /// Minimum delay between analysed frames, in milliseconds (0 = no limit).
  /// [level] is the level already decided for this reading.
  static int minFrameIntervalMs(DeviceHealth h, {HeatLevel? level}) {
    final heat = switch (level ?? heatOf(h)) {
      HeatLevel.normal => 0,
      HeatLevel.warm => 120, // ~8 fps
      HeatLevel.hot => 200, // 5 fps
      HeatLevel.critical => 333, // 3 fps: still warns, far less heat
    };
    final battery = lowBattery(h) ? 150 : (h.powerSave ? 100 : 0);
    return math.max(heat, battery);
  }
}

enum DeviceHealthEvent { overheating, criticalHeat, lowBattery, cooledDown }

/// Polls device health while detection runs, adapts the frame rate and
/// estimates battery drain so field tests can report real runtime.
class DeviceHealthMonitor {
  DeviceHealthMonitor({
    required this.onEvent,
    Future<DeviceHealth?> Function()? read,
    DateTime Function()? clock,
    this.pollEvery = const Duration(seconds: 20),
  }) : _read = read ?? _platformRead,
       _clock = clock ?? DateTime.now;

  static const channel = MethodChannel('navisense/device');

  final void Function(DeviceHealthEvent event) onEvent;
  final Future<DeviceHealth?> Function() _read;
  final DateTime Function() _clock;
  final Duration pollEvery;

  Timer? _timer;
  DeviceHealth? _health;
  HeatLevel _heat = HeatLevel.normal;
  bool _lowBatteryAnnounced = false;
  (DateTime, int)? _firstBattery;
  (DateTime, int)? _lastBattery;
  void Function(DeviceHealth health)? onReading;

  DeviceHealth? get health => _health;
  HeatLevel get heat => _heat;
  int get minFrameIntervalMs => _health == null
      ? 0
      : ThrottlePolicy.minFrameIntervalMs(_health!, level: _heat);

  /// Battery percent per hour while detecting (needs >= 10 min of data and a
  /// drop of >= 2 %). Null until measurable or while charging.
  double? get drainPercentPerHour {
    final first = _firstBattery, last = _lastBattery;
    if (first == null || last == null || _health?.charging == true) {
      return null;
    }
    final hours = last.$1.difference(first.$1).inSeconds / 3600;
    final drop = first.$2 - last.$2;
    if (hours < 1 / 6 || drop < 2) return null;
    return drop / hours;
  }

  /// Estimated hours of detection left at the measured drain rate.
  double? get estimatedHoursLeft {
    final rate = drainPercentPerHour;
    final percent = _health?.batteryPercent;
    if (rate == null || rate <= 0 || percent == null) return null;
    return percent / rate;
  }

  void start() {
    stop();
    _firstBattery = null;
    unawaited(poll());
    _timer = Timer.periodic(pollEvery, (_) => unawaited(poll()));
  }

  void stop() {
    _timer?.cancel();
    _timer = null;
  }

  Future<void> poll() async {
    DeviceHealth? reading;
    try {
      reading = await _read();
    } catch (error) {
      debugPrint('Device health unavailable: $error');
    }
    if (reading == null) return;
    accept(reading);
  }

  /// Visible for tests.
  void accept(DeviceHealth reading) {
    _health = reading;
    final now = _clock();
    final percent = reading.batteryPercent;
    if (percent != null) {
      if (reading.charging) {
        _firstBattery = null; // restart the measurement after charging
      } else {
        _firstBattery ??= (now, percent);
        _lastBattery = (now, percent);
      }
    }
    final before = _heat;
    final heat = _heat = ThrottlePolicy.heatOf(reading, before: before);
    onReading?.call(reading);

    if (heat != before) {
      final rising = heat.index > before.index;
      if (rising && heat == HeatLevel.critical) {
        onEvent(DeviceHealthEvent.criticalHeat);
      } else if (rising && heat == HeatLevel.hot) {
        onEvent(DeviceHealthEvent.overheating);
      } else if (!rising && heat == HeatLevel.normal) {
        onEvent(DeviceHealthEvent.cooledDown);
      }
    }
    if (ThrottlePolicy.lowBattery(reading)) {
      if (!_lowBatteryAnnounced) {
        _lowBatteryAnnounced = true;
        onEvent(DeviceHealthEvent.lowBattery);
      }
    } else if ((reading.batteryPercent ?? 0) > 20 || reading.charging) {
      _lowBatteryAnnounced = false;
    }
  }

  void dispose() => stop();

  static String? messageFor(DeviceHealthEvent event, DeviceHealth? health) =>
      switch (event) {
        DeviceHealthEvent.overheating =>
          'Телефон нагревается. Обнаружение немного замедлено.',
        DeviceHealthEvent.criticalHeat =>
          'Телефон перегрелся. Обнаружение замедлено, будьте осторожны.',
        DeviceHealthEvent.lowBattery =>
          'Низкий заряд батареи: ${health?.batteryPercent ?? 15} процентов.',
        DeviceHealthEvent.cooledDown => null, // silent; only logged
      };

  static Future<DeviceHealth?> _platformRead() async {
    final map = await channel.invokeMethod<Map<dynamic, dynamic>>('health');
    return map == null ? null : DeviceHealth.fromMap(map);
  }
}
