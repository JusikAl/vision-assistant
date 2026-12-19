import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';

import 'safety_diagnostics.dart';
import 'safety_service.dart';

/// Distinct vibration patterns, learnable by touch alone.
///
/// Android waveform timings: `[off, on, off, on, ...]` in milliseconds.
enum HapticPattern {
  /// Obstacle confirmed close ahead (P0): rapid insistent pulses.
  danger([0, 90, 60, 90, 60, 90, 60, 90, 60, 90]),

  /// Obstacle in the walking path (P1): one long buzz.
  center([0, 450]),

  /// Obstacle on the left: two short pulses.
  left([0, 120, 120, 120]),

  /// Obstacle on the right: three short pulses.
  right([0, 120, 120, 120, 120, 120]),

  /// Camera blind or detection stalled: long-short-long.
  systemWarning([0, 400, 150, 120, 150, 400]),

  /// Warnings stopped because the app left the screen. Feels the same as
  /// [systemWarning]; Android ignores a background app's vibration unless it
  /// is an alarm.
  background([0, 400, 150, 120, 150, 400], alarm: true),

  /// Detection/camera works again: one soft tap.
  recovered([0, 60]);

  const HapticPattern(this.timings, {this.alarm = false});
  final List<int> timings;
  final bool alarm;
}

/// Second alert channel next to speech. Works even when voice warnings are
/// off, and keeps its own cooldowns so a persistent obstacle does not buzz
/// continuously.
class HapticAlertService {
  HapticAlertService({
    Future<bool> Function(HapticPattern pattern)? vibrate,
    DateTime Function()? clock,
  }) : _vibrate = vibrate ?? _platformVibrate,
       _clock = clock ?? DateTime.now;

  static const channel = MethodChannel('navisense/device');

  /// Minimum gap between any two patterns so they never blur together.
  static const minGap = Duration(milliseconds: 1400);

  final Future<bool> Function(HapticPattern pattern) _vibrate;
  final DateTime Function() _clock;
  final Map<String, DateTime> _lastByKey = {};
  DateTime? _lastAny;
  bool enabled = true;

  /// Last pattern actually sent (diagnostics/tests).
  HapticPattern? lastPattern;

  static Duration cooldownFor(int priority) =>
      priority >= WarningPriority.p0.value
      ? const Duration(seconds: 3)
      : priority >= WarningPriority.p1.value
      ? const Duration(seconds: 6)
      : const Duration(seconds: 10);

  static HapticPattern? patternFor(SafetyAlert alert) {
    if (alert.priority >= WarningPriority.p0.value) return HapticPattern.danger;
    if (alert.priority >= WarningPriority.p1.value) return HapticPattern.center;
    if (alert.priority >= WarningPriority.p2.value) {
      return switch (alert.side) {
        'left' => HapticPattern.left,
        'right' => HapticPattern.right,
        _ => HapticPattern.center,
      };
    }
    return null; // P3 informational: speech only.
  }

  /// Called with the confirmed alerts of every detection result.
  void onAlerts(List<SafetyAlert> alerts) {
    if (!enabled || alerts.isEmpty) return;
    final now = _clock();
    SafetyAlert? best;
    for (final alert in alerts) {
      if (patternFor(alert) == null) continue;
      final last = _lastByKey[_keyOf(alert)];
      if (last != null && now.difference(last) < cooldownFor(alert.priority)) {
        continue;
      }
      if (best == null || alert.priority > best.priority) best = alert;
    }
    if (best == null) return;
    final urgent = best.priority >= WarningPriority.p0.value;
    if (!urgent && _lastAny != null && now.difference(_lastAny!) < minGap) {
      return;
    }
    _lastByKey[_keyOf(best)] = now;
    _lastByKey.removeWhere(
      (_, time) => now.difference(time) > const Duration(minutes: 2),
    );
    _play(patternFor(best)!, now);
  }

  /// An approaching object may vibrate once more within its cooldown, like
  /// its spoken warning.
  static String _keyOf(SafetyAlert alert) =>
      alert.approaching ? '${alert.key}:approaching' : alert.key;

  /// System-level warnings (blind camera, stalled detection, recovery).
  void signal(HapticPattern pattern) {
    if (!enabled) return;
    _play(pattern, _clock());
  }

  void _play(HapticPattern pattern, DateTime now) {
    _lastAny = now;
    lastPattern = pattern;
    unawaited(
      _vibrate(pattern).then<void>(
        (_) {},
        onError: (Object error) => debugPrint('Haptics unavailable: $error'),
      ),
    );
  }

  void reset() {
    _lastByKey.clear();
    _lastAny = null;
  }

  static Future<bool> _platformVibrate(HapticPattern pattern) async =>
      await channel.invokeMethod<bool>('vibrate', {
        'timings': pattern.timings,
        'alarm': pattern.alarm,
      }) ??
      false;
}
