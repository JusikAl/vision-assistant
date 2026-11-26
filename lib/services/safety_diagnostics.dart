import 'dart:convert';

import 'package:flutter/foundation.dart';

import 'diagnostic_log.dart';

/// Shared monotonic timeline. Wall time is only an event label.
class SafetyDiagnostics {
  SafetyDiagnostics({this.monotonicUs, this.sink, bool? verbose})
    : verbose =
          verbose ??
          (appDiagnosticsEnabled ||
              const bool.fromEnvironment('SAFETY_DIAGNOSTICS_ENABLED'));

  final int Function()? monotonicUs;
  final void Function(Map<String, Object?> event)? sink;
  final bool verbose;
  final Stopwatch _watch = Stopwatch()..start();
  final DateTime _origin = DateTime.now().toUtc();
  int get nowUs => monotonicUs?.call() ?? _watch.elapsedMicroseconds;
  DateTime now() => _origin.add(Duration(microseconds: nowUs));

  void emit(
    String event, {
    required String reason,
    Map<String, Object?> data = const {},
  }) {
    final criticalWarning =
        event == 'WARNING_SPOKEN' &&
        const {'P0', 'P1'}.contains(data['priority']);
    if (sink == null &&
        !verbose &&
        !event.endsWith('_ERROR') &&
        !criticalWarning) {
      return;
    }
    final record = <String, Object?>{
      'event': event,
      'timestamp': now().toIso8601String(),
      'monotonic_us': nowUs,
      'reason': reason,
      ...data,
    };
    if (sink != null) {
      sink!(record);
    } else {
      debugPrint(jsonEncode(record));
    }
  }

  void trace(String message) {
    if (verbose) debugPrint(message);
  }
}

/// Existing numeric API is retained: a larger value means more urgent speech.
enum WarningPriority {
  p0(4),
  p1(3),
  p2(2),
  p3(1);

  const WarningPriority(this.value);
  final int value;
  static String label(int value) => switch (value) {
    4 => 'P0',
    3 => 'P1',
    2 => 'P2',
    _ => 'P3',
  };
}
