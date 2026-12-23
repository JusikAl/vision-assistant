import 'dart:convert';
import 'dart:io';

import 'package:flutter/services.dart';

import '../../core/safety_config.dart';
import '../safety_service.dart';
import 'geo_zone_service.dart';

/// JSONL log of the geo-context experiment (one JSON object per line):
///
/// * `session`  — start: mode, thresholds, app version.
/// * `frame`    — every detection result: time, GPS, zone, mode, all
///   detections (class, confidence, box, applied threshold), alerts created.
/// * `speech`   — a warning started to play: its frame `seq`, class,
///   priority and applied threshold of every object behind it.
/// * `zones`    — every map response (or error) with its query position;
///   tool/geo_replay.py replays videos against exactly these zones.
///
/// Times: `t` is wall-clock UTC milliseconds since epoch (to align with a
/// screen or camera recording), `mono_ms` is monotonic since session start.
/// Off by default; enabled in the developer settings. Files are in the
/// app's external files directory, `geo-experiment/`:
/// `adb pull /sdcard/Android/data/kz.navisense.app/files/geo-experiment`.
class GeoExperimentLog {
  GeoExperimentLog._(this.file, this._sink);

  final File file;
  final IOSink _sink;
  final Stopwatch _mono = Stopwatch()..start();
  bool _closed = false;
  int _lines = 0;
  int get lines => _lines;

  static const _channel = MethodChannel('navigation/beta');

  /// Directory for experiment files: external app files on Android (pulled
  /// with adb), the system temp directory elsewhere (tests, desktop).
  static Future<Directory> directory() async {
    try {
      final path = await _channel.invokeMethod<String>('experimentDir');
      if (path != null && path.isNotEmpty) return Directory(path);
    } catch (_) {}
    return Directory('${Directory.systemTemp.path}/geo-experiment');
  }

  static Future<GeoExperimentLog> open({
    Directory? directory,
    DateTime? now,
  }) async {
    final dir = directory ?? await GeoExperimentLog.directory();
    await dir.create(recursive: true);
    final t = (now ?? DateTime.now()).toUtc();
    String two(int v) => v.toString().padLeft(2, '0');
    final name =
        'geo-${t.year}${two(t.month)}${two(t.day)}-'
        '${two(t.hour)}${two(t.minute)}${two(t.second)}Z.jsonl';
    final file = File('${dir.path}/$name');
    return GeoExperimentLog._(file, file.openWrite(mode: FileMode.append));
  }

  void _write(String type, Map<String, Object?> data) {
    if (_closed) return;
    _sink.writeln(
      jsonEncode({
        'type': type,
        't': DateTime.now().toUtc().millisecondsSinceEpoch,
        'mono_ms': _mono.elapsedMicroseconds ~/ 1000,
        ...data,
      }),
    );
    _lines++;
  }

  void session({
    required ThresholdMode mode,
    required String source,
    Map<String, Object?> extra = const {},
  }) {
    final config = SafetyConfig.current;
    _write('session', {
      'mode': mode.jsonName,
      'source': source,
      'model_sha256': config.modelSha256,
      'decode_threshold': config.decodeConfidence,
      // Absent in logs of builds that gave every stairs track its own
      // cooldown; tool/geo_replay.py replays those logs the old way.
      'same_stairs_gap_ms': SafetyService.sameStairsGap.inMilliseconds,
      // Absent in logs of builds without a speech floor (before build 25).
      'speech_min_confidence': config.speechMinConfidence,
      'class_thresholds': config.classThresholds,
      'geo': {
        'radius_m': config.geo.radiusM,
        'delta': config.geo.delta,
        'strategy': config.geo.strategy.name,
        'zone_confirmation_frames': config.geo.zoneConfirmationFrames,
        'lowered': {
          for (final e in config.geo.lowered.entries)
            e.key.name: e.value.toList(),
        },
      },
      'config_fallback': config.fallback,
      ...extra,
    });
  }

  static double _r(num v, [int digits = 1]) =>
      double.parse(v.toStringAsFixed(digits));

  void frame({
    required int seq,
    required ThresholdMode mode,
    required ZoneEstimate zone,
    required String source,
    required Iterable<dynamic> detections,
    required int imageWidth,
    required int imageHeight,
    required double frameAgeMs,
    required List<SafetyAlert> alerts,
    bool serverModel = false,
    String? engine,
    double? modelMs,
    bool sampled = false,
    int limitMs = 0,
  }) {
    final geo = GeoContext(zone: zone.zone, mode: mode);
    _write('frame', {
      'seq': seq,
      'mode': mode.jsonName,
      'source': source,
      ...zone.toJson(),
      'image': [imageWidth, imageHeight],
      'frame_age_ms': _r(frameAgeMs),
      // Absent before build 21 and for server results.
      'engine': ?engine,
      if (modelMs != null) 'model_ms': _r(modelMs),
      // The detector got only its own pixels of the frame (since build 23).
      if (sampled) 'sampled': true,
      // Pause between frames asked for by the heat and battery policy.
      if (limitMs > 0) 'limit_ms': limitMs,
      'detections': [
        for (final d in detections.take(80))
          if (d is Map &&
              d['confidence'] is num &&
              d['bbox'] is List &&
              (d['bbox'] as List).length == 4)
            {
              'c': '${d['class_name']}',
              'p': _r(d['confidence'] as num, 6),
              'b': [for (final v in d['bbox'] as List) _r(v as num, 2)],
              'thr': SafetyService.minConfidence(
                '${d['class_name']}',
                serverModel: serverModel,
                geo: geo,
              ),
            },
      ],
      'alerts': [
        for (final a in alerts)
          {
            'key': a.key,
            'priority': a.priority,
            'evidence': [for (final e in a.evidence) e.toJson()],
          },
      ],
    });
  }

  /// [timing]: see SafetyTtsService.speechTiming (absent in older logs).
  void speech(SafetyAlert alert, {Map<String, double> timing = const {}}) =>
      _write('speech', {
        'frame_seq': alert.frameSeq,
        'key': alert.key,
        'text': alert.text,
        'priority': alert.priority,
        'approaching': alert.approaching,
        'evidence': [for (final e in alert.evidence) e.toJson()],
        ...timing,
      });

  void zones(Map<String, Object?> record) => _write('zones', record);

  void note(String event, [Map<String, Object?> data = const {}]) =>
      _write('note', {'event': event, ...data});

  Future<void> close() async {
    if (_closed) return;
    _closed = true;
    await _sink.flush();
    await _sink.close();
  }
}
