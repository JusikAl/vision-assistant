import 'dart:async';
import 'dart:io';

import 'package:camera/camera.dart' show CameraImage, ImageFormatGroup;
import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart' show rootBundle;

import '../../core/safety_config.dart';
import '../cloud_access.dart';
import '../geo_context/geo_zone_service.dart';
import '../safety_service.dart';
import '../safety_tts_service.dart' show SpeechTrace;
import 'boot_clock.dart';
import 'saved_map_zones.dart';
import 'test_platform.dart';
import 'test_session.dart';
import 'voice_command_log.dart';

/// Field-test logging behind one switch (TEST_LOGGING: «Тестовый режим» in
/// the developer settings), off by default and remembered on the phone.
///
/// It only observes. Every entry point returns at once while the mode is
/// off, and swallows its own failures while it is on: a full disk or a bug
/// here must not cost a warning.
///
/// A session folder opens with the first record (a voice command, a mark or
/// Start) and covers one Start..Stop; the next Start opens another one.
class TestMode extends ChangeNotifier {
  TestMode({
    this.platform = const TestPlatform(),
    BootClock? clock,
    DateTime Function()? wall,
  }) : _clock = clock ?? BootClock(),
       _wall = wall ?? DateTime.now;

  final TestPlatform platform;
  final BootClock _clock;
  final DateTime Function() _wall;

  /// Every fifth analysed frame is saved as a picture.
  static const jpegEvery = 5;
  static const jpegQuality = 70;

  /// The wake word cannot fire while the app speaks; a miss marked within
  /// this time of the microphone coming back is noted as such.
  static const missWindowMs = 4000;

  bool _enabled = false;
  bool get enabled => _enabled;
  bool _disposed = false;
  Directory? _base;
  Map<String, Object?> _metadata = const {};
  TestSession? _session;
  TestSession? get session => _session;

  /// Shown when the mode cannot write at all.
  String? problem;

  int nowMs() => _clock.nowMs();
  int get _wallMs => _wall().millisecondsSinceEpoch;

  void _changed() {
    if (!_disposed) notifyListeners();
  }

  void _guard(void Function() body) {
    if (!_enabled) return;
    try {
      body();
    } catch (error) {
      final session = _session;
      if (session != null) {
        session.loggingErrors++;
        session.lastLoggingError = '$error';
      } else {
        problem = 'Запись не идёт: $error';
      }
      debugPrint('TEST LOG ERROR: $error');
    }
  }

  // ---------- switch ----------

  Future<void> load() async {
    try {
      if (!await platform.readEnabled()) return;
    } catch (_) {
      return; // No native side (tests, desktop): the mode stays off.
    }
    await _open();
  }

  Future<void> setEnabled(bool value) async {
    if (value == _enabled) return;
    if (value) {
      await _open();
    } else {
      _enabled = false;
      _voice = _lastVoice = null;
      lastMark = null;
      final session = _session;
      _session = null;
      _changed();
      await session?.close();
    }
    try {
      await platform.writeEnabled(_enabled);
    } catch (error) {
      debugPrint('TEST MODE not saved: $error');
    }
  }

  Future<void> _open() async {
    problem = null;
    try {
      _base = await platform.directory();
      _metadata = await platform.metadata();
      if (!_disposed) _enabled = true;
    } catch (error) {
      problem = 'Не удалось открыть папку для записи: $error';
    }
    _changed();
  }

  TestSession _ensure() => _session ??= TestSession.create(
    _base!,
    nowMs: nowMs(),
    wall: _wall(),
    info: {'device': _metadata},
  );

  // ---------- detection run ----------

  ThresholdMode _mode = ThresholdMode.uniform;

  /// `uniform`, `geo-threshold` or `geo-confirm`, as in tool/geo_replay.py.
  String get modeName => _mode == ThresholdMode.uniform
      ? 'uniform'
      : 'geo-${SafetyConfig.current.geo.strategy.name}';

  /// Zones without the website come from the bundled map.
  static bool usesSavedMap(CloudAccess access) => !access.configured;
  ZoneFetcher zoneFetcher(CloudAccess access) => usesSavedMap(access)
      ? SavedMapZones(rootBundle)
      : CloudZoneFetcher(access: access);

  /// Start of detection. Returns the folder for the older JSONL log.
  Directory? beginRun({
    required ThresholdMode mode,
    required String detail,
    required bool savedMap,
  }) {
    Directory? directory;
    _guard(() {
      _mode = mode;
      final previous = _session;
      if (previous != null && previous.hasRun) {
        _session = null;
        lastMark = null;
        unawaited(previous.close());
      }
      final session = _ensure()..hasRun = true;
      final config = SafetyConfig.current;
      session.info['run'] = {
        't_start_ms': nowMs(),
        'mode': modeName,
        'warning_detail': detail,
        'zone_source': savedMap ? 'saved_map' : 'website',
        'radius_m': config.geo.radiusM,
        'delta': config.geo.delta,
        'class_thresholds': config.classThresholds,
        'decode_threshold': config.decodeConfidence,
        'model_sha256': config.modelSha256,
        'same_stairs_gap_ms': SafetyService.sameStairsGap.inMilliseconds,
        'jpeg_every': jpegEvery,
        'jpeg_quality': jpegQuality,
        'build': kReleaseMode
            ? 'release'
            : kProfileMode
            ? 'profile'
            : 'debug',
      };
      session.saveInfo();
      directory = session.directory;
    });
    _changed();
    return directory;
  }

  void endRun() => _guard(() {
    final run = _session?.info['run'];
    if (run is Map) run['t_stop_ms'] = nowMs();
    unawaited(_session?.flush());
  });

  int _frameMs = 0, _frameWallMs = 0, _frameSeq = 0;
  ZoneEstimate zone = ZoneEstimate.off;

  /// Right before the safety loop evaluates a result: its events and the
  /// frame share one time, so events.csv joins frames.csv on `t_ms`.
  void frameStarts(int seq, ZoneEstimate estimate) {
    if (!_enabled) return;
    _frameMs = nowMs();
    _frameWallMs = _wallMs;
    _frameSeq = seq;
    zone = estimate;
  }

  bool _savingJpeg = false;
  int _lastJpegSeq = 0;

  /// Whether result number [seq] is due to be kept as a picture, which needs
  /// the whole camera frame. The frame after it is asked for before the
  /// picture is saved, so it is not due again at once; two later it is, in
  /// case the camera frame became another result than expected.
  bool wantsPicture(int seq) {
    if (_session == null || _savingJpeg) return false;
    final since = seq - _lastJpegSeq;
    return since == jpegEvery || since >= jpegEvery + 2;
  }

  void frame({
    required Iterable<dynamic> detections,
    required int imageWidth,
    required int imageHeight,
    required double frameAgeMs,
    CameraImage? image,
    int rotation = 0,
  }) => _guard(() {
    final session = _session;
    if (session == null) return;
    String? jpeg;
    if (_frameSeq < _lastJpegSeq) _lastJpegSeq = 0; // A new run.
    // A frame with only the detector's pixels waits for the next whole one.
    if (image != null &&
        image.format.group == ImageFormatGroup.nv21 &&
        _frameSeq - _lastJpegSeq >= jpegEvery) {
      if (_savingJpeg || image.planes.length != 1) {
        session.jpegSkipped++;
      } else {
        jpeg = '$_frameMs.jpg';
        _lastJpegSeq = _frameSeq;
      }
    }
    session.addFrame(
      tMs: _frameMs,
      wallMs: _frameWallMs,
      seq: _frameSeq,
      zone: zone,
      detections: detections,
      imageWidth: imageWidth,
      imageHeight: imageHeight,
      frameAgeMs: frameAgeMs,
      jpeg: jpeg,
    );
    if (jpeg != null) _saveJpeg(session, jpeg, image!, rotation);
  });

  void _saveJpeg(
    TestSession session,
    String name,
    CameraImage image,
    int rotation,
  ) {
    final plane = image.planes.first;
    _savingJpeg = true;
    unawaited(
      platform
          .saveFrame(
            path: '${session.directory.path}/frames/$name',
            nv21: plane.bytes,
            width: image.width,
            height: image.height,
            stride: plane.bytesPerRow,
            rotation: rotation,
            quality: jpegQuality,
          )
          .then(
            (_) => session.jpegSaved++,
            onError: (Object error) {
              session.jpegFailed++;
              session.lastLoggingError = 'jpeg: $error';
            },
          )
          .whenComplete(() => _savingJpeg = false),
    );
  }

  /// [SafetyService.onTrack]: called inside the evaluation of this frame.
  void track(
    bool confirmed,
    String className,
    int trackId,
    double threshold,
    double confidence,
  ) => _guard(() {
    _session?.addEvent(
      confirmed ? 'confirm' : 'above_threshold_first',
      tMs: _frameMs,
      wallMs: _frameWallMs,
      mode: modeName,
      zone: zone.zone,
      trackId: trackId,
      className: className,
      threshold: threshold,
      frameSeq: _frameSeq,
      confidence: confidence,
    );
  });

  // ---------- speech ----------

  /// [SafetyTtsService.onSpeechTrace]: the engine reported a start, or the
  /// phrase ended. This is the software callback, not a recorded sound.
  void speech(SpeechTrace trace) => _guard(() {
    final at = nowMs();
    final alert = trace.alert;
    if (alert != null) {
      _session?.addSpeech(
        trace.started ? 'speech_start' : 'speech_end',
        alert,
        tMs: at,
        wallMs: _wallMs,
        mode: modeName,
        zone: zone.zone,
        reason: trace.started ? null : trace.reason,
      );
      return;
    }
    final row = _voice;
    if (row == null) return;
    if (trace.text == _ackText) {
      if (trace.started) row.ackStartMs ??= at;
      return;
    }
    // A description is spoken with its owner; other replies have none.
    if (_vlmCommand && trace.owner == null && row.error.isEmpty) return;
    if (trace.started) {
      row.speechStartMs ??= at;
    } else if (row.speechStartMs != null) {
      row.speechEndMs = at; // the last part of a streamed answer wins
    }
  });

  // ---------- voice commands ----------

  VoiceCommandRow? _voice;
  String? _ackText;
  bool _vlmCommand = false;
  VoiceCommandRow? _lastVoice;

  /// The finished command the tester has not marked yet.
  VoiceCommandRow? get toMark =>
      _enabled && _lastVoice != null && !_lastVoice!.marked ? _lastVoice : null;

  int? _listeningSince;
  bool _wakeListening = false;
  void wakeListening(bool value) {
    if (value == _wakeListening) return;
    _wakeListening = value;
    if (value) _listeningSince = nowMs();
  }

  /// The microphone starts listening for a command.
  void voiceBegin({required bool fromWake, int? wakeMs, double? score}) =>
      _guard(() {
        final session = _ensure();
        _ackText = null;
        _vlmCommand = false;
        _voice = session.voice.add(
          fromWake ? VoiceTrigger.wake : VoiceTrigger.button,
          createdMs: nowMs(),
          wallMs: _wallMs,
        );
        if (fromWake) {
          _voice!
            ..wakeMs = wakeMs ?? nowMs()
            ..wakeScore = score;
        }
        session.voice.save();
      });

  /// The wake word fired, but no command could start ([reason]). A row
  /// still in progress keeps going.
  void wakeWithoutCommand(String reason, {int? wakeMs, double? score}) =>
      _guard(() {
        final session = _ensure();
        final at = nowMs();
        _lastVoice =
            session.voice.add(VoiceTrigger.wake, createdMs: at, wallMs: _wallMs)
              ..wakeMs = wakeMs ?? at
              ..wakeScore = score
              ..error = reason;
        session.voice.save();
        _changed();
      });

  void voiceRecognized(String text, {int? cmdEndMs, int? finalMs}) =>
      _guard(() {
        _voice
          ?..recognizedText = text
          ..cmdEndMs = cmdEndMs
          ..finalMs = finalMs;
      });

  void voiceMatched(String command, {String? recognized}) => _guard(() {
    final row = _voice;
    if (row == null) return;
    row.matchedCommand = command;
    if (recognized != null) row.recognizedText = recognized;
  });

  /// Keeps the first reason: it is the cause, later ones follow from it.
  void voiceError(String reason) => _guard(() {
    final row = _voice;
    if (row != null && row.error.isEmpty) row.error = reason;
  });

  /// «Смотрю, подождите»: spoken before the request, not the answer.
  void voiceAck(String text) => _guard(() {
    _ackText = text;
    _vlmCommand = true;
  });

  /// [VlmService.onTrace].
  void vlm(String moment, {Object? error}) => _guard(() {
    final row = _voice;
    if (row == null) return;
    switch (moment) {
      case 'request':
        row.requestSentMs ??= nowMs();
      case 'sentence':
        row.firstSentenceMs ??= nowMs();
      case 'error':
        voiceError('$error');
    }
  });

  /// The VLM finished: who answered, or why there is no answer.
  void voiceAnswer(String? answer, Map<String, dynamic>? measured) =>
      _guard(() {
        final row = _voice;
        if (row == null) return;
        if (answer == null) {
          if (row.error.isEmpty) row.error = 'vlm_cancelled';
          return;
        }
        // Only the LAN server streams, so an answer cut short is Qwen's.
        row.source = switch (measured?['provider']) {
          'claude' => 'claude',
          'offline_ocr' => 'ocr',
          _ => 'qwen',
        };
        final cut = measured?['stream_error'];
        if (cut != null && row.error.isEmpty) row.error = 'answer_cut: $cut';
      });

  void voiceFinish() => _guard(() {
    final row = _voice;
    if (row == null) return;
    _voice = null;
    _lastVoice = row;
    row.log.save();
    _changed();
  });

  // ---------- buttons ----------

  /// «Распознано верно / Неверно», with what was really said.
  void markVoice(
    VoiceCommandRow row, {
    required bool correct,
    String said = '',
  }) => _guard(() {
    row
      ..correct = correct
      ..saidText = said.trim().isEmpty && correct
          ? row.recognizedText
          : said.trim();
    row.log.save();
    _changed();
  });

  /// «Я не звал»: the wake word fired on its own.
  void markFalseWake(VoiceCommandRow row) => _guard(() {
    row.falseWake = true;
    row.log.save();
    _changed();
  });

  /// «Не сработало»: the wake word was said and nothing happened.
  void markMissedWake() => _guard(() {
    final at = nowMs();
    final since = _listeningSince;
    final session = _ensure();
    session.voice
        .add(VoiceTrigger.missed, createdMs: at, wallMs: _wallMs)
        .error = !_wakeListening || since == null || at - since < missWindowMs
        ? 'wake_missed_mic_busy'
        : 'wake_missed';
    session.voice.save();
    _changed();
  });

  GeoZone? lastMark;
  void markZone(GeoZone trueZone) => _guard(() {
    lastMark = trueZone;
    _ensure().marks.add([
      nowMs(),
      trueZone.name,
      _wallMs,
      zone.zone.name,
      zone.position?.lat,
      zone.position?.lon,
      zone.accuracyM,
    ]);
    _changed();
  });

  /// File name of the picture, or an explanation for the tester.
  Future<(bool, String)> screenshot() async {
    if (!_enabled) return (false, 'Тестовый режим выключен');
    try {
      final name = '${nowMs()}.png';
      await platform.screenshot(
        '${_ensure().directory.path}/screenshots/$name',
      );
      return (true, name);
    } catch (error) {
      return (false, 'Снимок не сохранён: $error');
    }
  }

  /// Newest first.
  Future<List<String>> sessionNames() async {
    final base = _base;
    if (base == null || !base.existsSync()) return const [];
    final names = [
      await for (final entry in base.list())
        if (entry is Directory)
          entry.uri.pathSegments.lastWhere((s) => s.isNotEmpty),
    ].where((name) => name.startsWith('session_')).toList()..sort();
    return names.reversed.toList();
  }

  Future<String?> export(String name) async {
    try {
      await _session?.flush();
      await _lastVoice?.log.flush();
      await platform.share('${_base!.path}/$name');
      return null;
    } catch (error) {
      return 'Экспорт не удался: $error';
    }
  }

  /// The app goes to the background: nothing may stay only in memory.
  void background() => _guard(() => unawaited(_session?.flush()));

  @override
  void dispose() {
    if (_disposed) return;
    _disposed = true;
    unawaited(_session?.close());
    super.dispose();
  }
}
