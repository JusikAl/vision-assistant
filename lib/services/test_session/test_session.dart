import 'dart:async';
import 'dart:convert';
import 'dart:io';

import '../../core/safety_config.dart';
import '../geo_context/geo_zone_service.dart';
import '../safety_service.dart';
import 'csv.dart';
import 'voice_command_log.dart';

/// Files of one field-test run: `session_<date>_<time>/`.
///
/// * frames.csv — one row per detection (every box the decoder keeps, from
///   0.10 up, not only those above a warning threshold); a frame without
///   detections is one row with an empty class;
/// * events.csv — first box above the threshold, confirmation, start and end
///   of a spoken warning, per object;
/// * gt_marks.csv — the tester's zone marks; a mark holds until the next one;
/// * voice_commands.csv — see [VoiceCommandLog];
/// * geo-….jsonl — the app's older experiment log, with every map answer:
///   tool/replay_geocontext.py --radius needs the map objects;
/// * `frames/<t_ms>.jpg`, `screenshots/<t_ms>.png`, session.json.
///
/// `t_ms` is [BootClock] time, `wall_ms` is UTC milliseconds since 1970.
class TestSession {
  TestSession._(this.directory, this.info)
    : frames = CsvFile(File('${directory.path}/frames.csv'), framesHeader),
      events = CsvFile(File('${directory.path}/events.csv'), eventsHeader),
      marks = CsvFile(File('${directory.path}/gt_marks.csv'), marksHeader),
      voice = VoiceCommandLog(File('${directory.path}/voice_commands.csv')) {
    voice.save();
  }

  factory TestSession.create(
    Directory base, {
    required int nowMs,
    required DateTime wall,
    Map<String, Object?> info = const {},
  }) {
    final t = wall.toLocal();
    String two(int v) => v.toString().padLeft(2, '0');
    final name =
        'session_${t.year}-${two(t.month)}-${two(t.day)}_'
        '${two(t.hour)}-${two(t.minute)}-${two(t.second)}';
    var directory = Directory('${base.path}/$name');
    for (var i = 2; directory.existsSync(); i++) {
      directory = Directory('${base.path}/${name}_$i');
    }
    Directory('${directory.path}/frames').createSync(recursive: true);
    Directory('${directory.path}/screenshots').createSync();
    final session = TestSession._(directory, {
      'schema': 1,
      'name': directory.uri.pathSegments.lastWhere((s) => s.isNotEmpty),
      'started': {
        't_ms': nowMs,
        'wall_ms': wall.millisecondsSinceEpoch,
        'local': t.toIso8601String(),
        'utc_offset_min': t.timeZoneOffset.inMinutes,
      },
      ...info,
    });
    session.saveInfo();
    return session;
  }

  final Directory directory;
  final Map<String, Object?> info;
  final CsvFile frames, events, marks;
  final VoiceCommandLog voice;

  /// Detection has run in this session; the next Start opens a new one.
  bool hasRun = false;
  int frameCount = 0, jpegSaved = 0, jpegSkipped = 0, jpegFailed = 0;

  /// Failures of the logging itself: they never reach the app.
  int loggingErrors = 0;
  String? lastLoggingError;

  String get name => info['name'] as String;

  /// What the tester must know: rows are being lost.
  String? get trouble =>
      frames.error ??
      events.error ??
      marks.error ??
      voice.error ??
      (loggingErrors > 0 ? '$loggingErrors × $lastLoggingError' : null);

  static const framesHeader = [
    't_ms',
    'lat',
    'lon',
    'gps_acc_m',
    'gps_age_ms',
    'zone',
    'class',
    'conf',
    'x1',
    'y1',
    'x2',
    'y2',
    // Beyond the requested columns: the replay needs the frame size, its
    // age (frames older than 1.5 s are dropped) and the frame number.
    'wall_ms',
    'seq',
    'img_w',
    'img_h',
    'frame_age_ms',
    'zone_reason',
    'jpeg',
  ];
  static const eventsHeader = [
    't_ms',
    'event',
    'object_track_id',
    'class',
    'zone',
    'threshold_used',
    'mode',
    'wall_ms',
    'frame_seq',
    'conf',
    'priority',
    'reason',
    'text',
  ];
  static const marksHeader = [
    't_ms',
    'true_zone',
    'wall_ms',
    'app_zone',
    'lat',
    'lon',
    'gps_acc_m',
  ];

  /// App class key: what the thresholds and the replay use ("person",
  /// "traffic barrel"), not the model's own spelling.
  static String classKey(Object? name) {
    final key = '$name'.trim().toLowerCase();
    return key == 'teraffic barrel' ? 'traffic barrel' : key;
  }

  static double _r(num v, int digits) =>
      double.parse(v.toStringAsFixed(digits));

  void addFrame({
    required int tMs,
    required int wallMs,
    required int seq,
    required ZoneEstimate zone,
    required Iterable<dynamic> detections,
    required int imageWidth,
    required int imageHeight,
    required double frameAgeMs,
    String? jpeg,
  }) {
    frameCount++;
    void row(String? name, num? confidence, List<dynamic>? box) => frames.add([
      tMs,
      zone.position?.lat,
      zone.position?.lon,
      zone.accuracyM == null ? null : _r(zone.accuracyM!, 1),
      zone.fixAgeMs,
      zone.zone.name,
      name,
      confidence == null ? null : _r(confidence, 6),
      for (var i = 0; i < 4; i++) box == null ? null : _r(box[i] as num, 2),
      wallMs,
      seq,
      imageWidth,
      imageHeight,
      _r(frameAgeMs, 1),
      zone.reason.name,
      jpeg,
    ]);
    var any = false;
    for (final d in detections.take(80)) {
      if (d is! Map || d['confidence'] is! num) continue;
      final box = d['bbox'];
      if (box is! List || box.length != 4) continue;
      any = true;
      row(classKey(d['class_name']), d['confidence'] as num, box);
    }
    if (!any) row(null, null, null);
  }

  void addEvent(
    String event, {
    required int tMs,
    required int wallMs,
    required String mode,
    required GeoZone zone,
    int? trackId,
    String? className,
    double? threshold,
    int? frameSeq,
    double? confidence,
    int? priority,
    String? reason,
    String? text,
  }) => events.add([
    tMs,
    event,
    trackId,
    className,
    zone.name,
    threshold,
    mode,
    wallMs,
    frameSeq,
    confidence == null ? null : _r(confidence, 4),
    priority,
    reason,
    text,
  ]);

  /// One row per object behind the warning.
  void addSpeech(
    String event,
    SafetyAlert alert, {
    required int tMs,
    required int wallMs,
    required String mode,
    required GeoZone zone,
    String? reason,
  }) {
    for (final e in alert.evidence) {
      addEvent(
        event,
        tMs: tMs,
        wallMs: wallMs,
        mode: mode,
        zone: zone,
        trackId: e.trackId,
        className: e.className,
        threshold: e.threshold,
        frameSeq: alert.frameSeq,
        confidence: e.confidence,
        priority: alert.priority,
        reason: reason,
        text: alert.text,
      );
    }
  }

  Future<void>? _saving;
  bool _infoDirty = false;
  void saveInfo() {
    _infoDirty = true;
    _saving ??= _saveInfo().whenComplete(() {
      _saving = null;
      if (_infoDirty) saveInfo();
    });
  }

  Future<void> _saveInfo() async {
    _infoDirty = false;
    try {
      await File('${directory.path}/session.json').writeAsString(
        const JsonEncoder.withIndent('  ').convert({
          ...info,
          'counts': {
            'frames': frameCount,
            'jpeg_saved': jpegSaved,
            'jpeg_skipped_busy': jpegSkipped,
            'jpeg_failed': jpegFailed,
            'events': events.rows,
            'gt_marks': marks.rows,
            'voice_rows': voice.rows.length,
          },
          'logging_errors': {
            'count': loggingErrors,
            'last': lastLoggingError,
            'files': [
              for (final e in [
                frames.error,
                events.error,
                marks.error,
                voice.error,
              ])
                ?e,
            ],
          },
        }),
        flush: true,
      );
    } catch (_) {}
  }

  Future<void> flush() async {
    saveInfo();
    await Future.wait([
      frames.flush(),
      events.flush(),
      marks.flush(),
      voice.flush(),
    ]);
    while (_saving != null) {
      await _saving;
    }
  }

  /// Voice rows can still be marked afterwards.
  Future<void> close() async {
    await Future.wait([frames.close(), events.close(), marks.close()]);
    await flush();
  }
}
