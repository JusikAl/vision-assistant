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
  static HeatLevel heatOf(DeviceHealth h) {
    final status = h.thermalStatus;
    if (status >= 4) return HeatLevel.critical;
    if (status == 3) return HeatLevel.hot;
    if (status == 2) return HeatLevel.warm;
    if (status >= 0) return HeatLevel.normal;
    // No thermal API: fall back to battery temperature.
    final celsius = h.batteryCelsius;
    if (celsius == null) return HeatLevel.normal;
    if (celsius >= 47) return HeatLevel.critical;
    if (celsius >= 44) return HeatLevel.hot;
    if (celsius >= 41) return HeatLevel.warm;
    return HeatLevel.normal;
  }

  static bool lowBattery(DeviceHealth h) =>
      !h.charging && (h.batteryPercent ?? 100) <= 15;

  /// Minimum delay between analysed frames, in milliseconds (0 = no limit).
  static int minFrameIntervalMs(DeviceHealth h) {
    final heat = switch (heatOf(h)) {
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
  int get minFrameIntervalMs =>
      _health == null ? 0 : ThrottlePolicy.minFrameIntervalMs(_health!);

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
    onReading?.call(reading);

    final heat = ThrottlePolicy.heatOf(reading);
    if (heat != _heat) {
      final rising = heat.index > _heat.index;
      _heat = heat;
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
