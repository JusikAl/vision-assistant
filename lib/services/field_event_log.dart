/// What happened on a real route; exported with the beta report.
enum FieldEventType {
  sessionStart,
  sessionStop,

  /// A confirmed warning (priority >= P2) was raised.
  warning,
  cameraBlind,
  cameraRecovered,
  detectionStalled,
  detectionRecovered,
  overheating,
  lowBattery,

  /// The user marked that an obstacle was NOT announced.
  userMissedObstacle,

  /// The user marked the last warning as wrong.
  userFalseAlarm,
}

/// Bounded, privacy-preserving log of field events: no images, audio,
/// location or transcripts; only event types, object classes and timing.
///
/// Missed obstacles and false alarms on real routes matter more than mAP;
/// this turns beta walks into numbers (see [summary]).
class FieldEventLog {
  FieldEventLog({DateTime Function()? clock}) : _clock = clock ?? DateTime.now {
    _origin = _clock();
  }

  static const maxEvents = 400;

  /// The same warning key is logged at most this often.
  static const warningDedup = Duration(seconds: 10);

  /// A "false alarm" mark refers to a warning at most this old.
  static const markWindow = Duration(seconds: 15);

  final DateTime Function() _clock;
  late final DateTime _origin;
  final List<Map<String, Object>> _events = [];
  final Map<String, DateTime> _lastWarning = {};
  final Map<FieldEventType, int> _counts = {};
  (DateTime, String, int)? _latestWarning;

  List<Map<String, Object>> get events => List.unmodifiable(_events);
  int count(FieldEventType type) => _counts[type] ?? 0;

  void add(FieldEventType type, {String? key, int? priority, String? mode}) {
    final now = _clock();
    _counts[type] = count(type) + 1;
    if (_events.length == maxEvents) _events.removeAt(0);
    _events.add({
      't_s': (now.difference(_origin).inMilliseconds / 1000).round(),
      'type': type.name,
      if (key != null && _safeKey.hasMatch(key)) 'key': key,
      'priority': ?priority,
      if (mode != null && _safeKey.hasMatch(mode)) 'mode': mode,
    });
  }

  /// Logs a raised warning, deduplicated per key.
  void warning(String key, int priority, {String? mode}) {
    final now = _clock();
    _latestWarning = (now, key, priority);
    final last = _lastWarning[key];
    if (last != null && now.difference(last) < warningDedup) return;
    _lastWarning[key] = now;
    _lastWarning.removeWhere(
      (_, time) => now.difference(time) > const Duration(minutes: 5),
    );
    add(FieldEventType.warning, key: key, priority: priority, mode: mode);
  }

  /// User says the latest warning was wrong. Returns false if there was no
  /// recent warning to attach the mark to (it is still counted).
  bool markFalseAlarm({String? mode}) {
    final latest = _latestWarning;
    final recent =
        latest != null && _clock().difference(latest.$1) <= markWindow;
    add(
      FieldEventType.userFalseAlarm,
      key: recent ? latest.$2 : null,
      priority: recent ? latest.$3 : null,
      mode: mode,
    );
    return recent;
  }

  void markMissedObstacle({String? mode}) =>
      add(FieldEventType.userMissedObstacle, mode: mode);

  Map<String, Object> get summary {
    final warnings = count(FieldEventType.warning);
    final falseAlarms = count(FieldEventType.userFalseAlarm);
    return {
      'warnings': warnings,
      'missed_obstacles': count(FieldEventType.userMissedObstacle),
      'false_alarms': falseAlarms,
      if (warnings > 0)
        'false_alarm_ratio': double.parse(
          (falseAlarms / warnings).toStringAsFixed(3),
        ),
      'camera_blind': count(FieldEventType.cameraBlind),
      'detection_stalled': count(FieldEventType.detectionStalled),
      'overheating': count(FieldEventType.overheating),
    };
  }

  Map<String, Object> toJson() => {'summary': summary, 'events': events};

  static final _safeKey = RegExp(r'^[A-Za-z0-9 _:.-]{1,64}$');
}
