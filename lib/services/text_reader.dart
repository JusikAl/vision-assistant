import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';

import 'ocr_text.dart';
import 'vlm_service.dart' show VlmFrame, VlmTask;

enum ReadingState { idle, capturing, reading, speaking, cancelled, error }

/// The on-phone recognizer (OcrEngine.kt: PaddleOCR PP-OCRv5, Cyrillic with
/// Kazakh letters, Latin and digits).
abstract interface class TextRecognizer {
  /// Loads the models ahead of the first request.
  Future<void> warmUp();

  /// Text lines of [jpeg]; [roll] is the phone's sideways tilt in degrees
  /// (CameraTilt.roll), null when unknown.
  Future<List<OcrLine>> read(Uint8List jpeg, double? roll);
}

class NativeTextRecognizer implements TextRecognizer {
  const NativeTextRecognizer();
  static const channel = MethodChannel('navisense/ocr');

  @override
  Future<void> warmUp() => channel.invokeMethod<void>('warmUp');

  @override
  Future<List<OcrLine>> read(Uint8List jpeg, double? roll) async {
    final reply = await channel.invokeMapMethod<String, dynamic>('read', {
      'jpeg': jpeg,
      'roll': roll,
    });
    return [
      for (final raw in (reply?['lines'] as List?) ?? const [])
        ?OcrLine.fromMap(raw),
    ];
  }
}

/// «прочитай» and «какой автобус»: text on the camera picture, read on the
/// phone. It has no network backend and shares no state with the scene
/// description (VlmService), so neither a missing connection nor a
/// description that hangs can delay it, and the picture never leaves the
/// phone. The answer quotes the sign word for word; nothing else is said, so
/// there is no model wording for VlmAnswerFilter to check.
class TextReader {
  TextReader({
    required this.capture,
    required this.speak,
    required this.cancelSpeech,
    this.recognizer = const NativeTextRecognizer(),
    this.roll,
    this.captureTimeout = const Duration(seconds: 9),
    this.readTimeout = const Duration(seconds: 12),
  });

  final TextRecognizer recognizer;

  /// One fresh picture; [task] tells what to look at (a bus is cropped out).
  final Future<VlmFrame> Function() capture;

  /// The phone's tilt when the picture was taken, null when unknown.
  final Future<double?> Function()? roll;
  final Future<void> Function(
    String text,
    Object owner,
    bool Function() isCurrent,
  )
  speak;
  final void Function(Object owner) cancelSpeech;
  final Duration captureTimeout, readTimeout;

  static const noPicture = 'Нет снимка с камеры. Попробуйте ещё раз.';
  static const failed = 'Не удалось прочитать текст. Попробуйте ещё раз.';

  ReadingState state = ReadingState.idle;
  String statusText = '';

  /// What the running request reads; the frame grabber asks for it.
  VlmTask task = VlmTask.read;
  Map<String, dynamic>? lastMeasurement;
  void Function()? onChanged;

  /// Field-test log, the same moments as VlmService.onTrace.
  void Function(String moment, {Object? error})? onTrace;

  int _epoch = 0;
  bool _disposed = false;
  Object? _speechOwner;
  Completer<void>? _cancelled;

  bool get isBusy =>
      state == ReadingState.capturing ||
      state == ReadingState.reading ||
      state == ReadingState.speaking;

  void _set(ReadingState value, String message) {
    state = value;
    statusText = message;
    onChanged?.call();
  }

  /// Loads the models in advance; a failure shows up at the first request.
  Future<void> warmUp() async {
    try {
      await recognizer.warmUp();
    } on PlatformException {
      // Loading is tried again by the first request.
    } on MissingPluginException {
      // No native side (tests).
    }
  }

  /// Reads the picture and speaks the answer. A request that is still running
  /// is replaced: the user points the camera again and asks again.
  Future<String?> read(VlmTask what) async {
    if (what == VlmTask.describe) throw ArgumentError.value(what);
    if (_disposed) return null;
    cancel();
    final epoch = ++_epoch;
    bool current() => !_disposed && epoch == _epoch;
    final cancelled = _cancelled = Completer<void>();
    // Completes with null as soon as the request is cancelled or replaced.
    Future<T?> unlessCancelled<T>(Future<T> work) =>
        Future.any<T?>([work, cancelled.future.then((_) => null)]);
    final owner = _speechOwner = Object();
    task = what;
    lastMeasurement = null;
    final watch = Stopwatch()..start();
    final progress = what.progress;
    var message = noPicture;
    try {
      _set(ReadingState.capturing, progress);
      final frame = await unlessCancelled(capture().timeout(captureTimeout));
      if (!current() || frame == null) return null;
      final tilt = await unlessCancelled(roll?.call() ?? Future.value());
      if (!current()) return null;
      message = failed;
      _set(ReadingState.reading, progress);
      onTrace?.call('request');
      final ocrWatch = Stopwatch()..start();
      final lines = await unlessCancelled(
        recognizer.read(frame.jpeg, tilt).timeout(readTimeout),
      );
      if (!current() || lines == null) return null;
      onTrace?.call('sentence');
      final answer = what == VlmTask.bus
          ? OcrText.spokenBus(lines)
          : OcrText.spokenText(lines);
      lastMeasurement = {
        'provider': 'offline_ocr',
        'ocr_ms': ocrWatch.elapsedMicroseconds / 1000,
        'ocr_lines': lines.length,
        'roll': tilt,
        'frame_acquisition_ms': frame.acquisitionMs,
        'capture_preprocessing_ms': frame.preprocessingMs,
        'jpeg_bytes': frame.jpeg.length,
        'full_response_ms': watch.elapsedMicroseconds / 1000,
      };
      // Never the text itself: a sign may hold somebody's name or address.
      debugPrint(
        'OCR PERF task=${what.name} total_ms=${watch.elapsedMilliseconds} '
        'ocr_ms=${ocrWatch.elapsedMilliseconds} lines=${lines.length} '
        'roll=${tilt?.round()}',
      );
      _set(ReadingState.speaking, answer);
      await speak(answer, owner, current);
      if (!current()) return null;
      _set(ReadingState.idle, answer);
      return answer;
    } catch (error) {
      if (!current()) return null;
      debugPrint('OCR ERROR task=${what.name}: $error');
      onTrace?.call('error', error: error);
      _set(ReadingState.error, message);
      try {
        await speak(message, owner, current);
      } catch (_) {
        // The speech service recovers by itself.
      }
      return null;
    }
  }

  void cancel() {
    ++_epoch;
    final cancelled = _cancelled;
    _cancelled = null;
    if (cancelled != null && !cancelled.isCompleted) cancelled.complete();
    final owner = _speechOwner;
    _speechOwner = null;
    if (owner != null) cancelSpeech(owner);
    if (!_disposed && isBusy) _set(ReadingState.cancelled, 'Чтение отменено');
  }

  void dispose() {
    if (_disposed) return;
    cancel();
    _disposed = true;
  }
}
