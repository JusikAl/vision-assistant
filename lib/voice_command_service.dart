import 'services/diagnostic_log.dart';

import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:speech_to_text/speech_to_text.dart' as stt;

/// Short speech-recognition sessions for voice commands.
/// Not a true, continuous/offline wake-word engine.
enum VoiceState { idle, listening, processing, speaking, error }

class VoiceCommandService {
  VoiceCommandService({
    stt.SpeechToText? speech,
    this.preferOnDevice = const bool.fromEnvironment('STT_ON_DEVICE'),
  }) : _speech = speech ?? stt.SpeechToText();
  final stt.SpeechToText _speech;
  final bool preferOnDevice;
  Future<void> _operations = Future.value();
  int _requestId = 0;
  bool _speaking = false;
  VoiceState state = VoiceState.idle;
  final Stopwatch _recognitionWatch = Stopwatch();
  double lastRecognitionMs = 0;
  void Function(double milliseconds)? onRecognitionMeasured;

  Future<void> _serialize(Future<void> Function() action) {
    final next = _operations.then((_) => action());
    _operations = next.catchError((Object _) {});
    return next;
  }

  Future<void> setSpeaking(bool value) async {
    _speaking = value;
    if (value) await cancel();
    state = value ? VoiceState.speaking : VoiceState.idle;
  }

  Future<bool>? _initialization;
  Timer? _finalResultTimer;
  Timer? _watchdogTimer;

  bool _disposed = false;
  bool _active = false;
  bool _completed = false;
  int _sessionId = 0;

  String? _localeId;
  String _lastPartial = '';

  void Function(String)? _onResult;
  void Function(String)? _onPartial;
  void Function(String)? _onError;
  void Function()? _onDone;
  bool Function(String)? _acceptPartial;

  /// FIX: тайминги вынесены в константы.
  static const Duration _watchdogTimeout = Duration(seconds: 18);
  static const Duration _finalResultDelay = Duration(milliseconds: 800);
  static const Duration _listenFor = Duration(seconds: 12);
  static const Duration _pauseFor = Duration(seconds: 3);

  bool get isListening => _active && _speech.isListening;

  Future<bool> initialize() async {
    if (_disposed) return false;
    final pending = _initialization ??= _initializeOnce();
    try {
      final available = await pending;
      if (!available) _initialization = null;
      return available;
    } catch (_) {
      _initialization = null;
      rethrow;
    }
  }

  Future<bool> _initializeOnce() async {
    final available = await _speech.initialize(
      onError: (error) {
        debugPrint('STT ERROR: ${error.errorMsg}');
        _handleEngineError(error.errorMsg);
      },
      onStatus: (status) {
        diagnosticLog('STT STATUS: $status');
        if (!_active || _completed) return;
        if (status == stt.SpeechToText.doneStatus ||
            status == stt.SpeechToText.notListeningStatus) {
          // FIX: не вызываем _onDone здесь — он будет вызван из _finish*.
          _scheduleFinalResult(_sessionId);
        }
      },
      options: [stt.SpeechToText.androidNoBluetooth],
    );

    if (!available) return false;

    final locales = await _speech.locales();
    _localeId = null;
    for (final locale in locales) {
      if (locale.localeId.toLowerCase().startsWith('ru')) {
        _localeId = locale.localeId;
        break;
      }
    }
    diagnosticLog('STT Russian locale: $_localeId');
    return true;
  }

  /// If [acceptPartial] returns true, completes immediately on that partial
  /// transcript. It avoids losing recognized wake phrases when Android never
  /// sends a final result.
  Future<void> listen({
    required void Function(String text) onResult,
    required void Function(String text) onPartial,
    required void Function(String error) onError,
    required void Function() onDone,
    bool Function(String text)? acceptPartial,
  }) {
    final request = ++_requestId;
    return _serialize(() async {
      if (_disposed || _speaking || request != _requestId) return;
      await _listen(
        request: request,
        onResult: onResult,
        onPartial: onPartial,
        onError: onError,
        onDone: onDone,
        acceptPartial: acceptPartial,
      );
    });
  }

  Future<void> _listen({
    required int request,
    required void Function(String) onResult,
    required void Function(String) onPartial,
    required void Function(String) onError,
    required void Function() onDone,
    bool Function(String)? acceptPartial,
  }) async {
    if (_disposed) return;
    if (_active) await _cancelInternal();

    bool available;
    try {
      available = await initialize();
    } catch (error) {
      if (_disposed || request != _requestId) return;
      state = VoiceState.error;
      onError('Инициализация распознавания: $error');
      // FIX: гарантируем onDone даже при ошибке инициализации.
      onDone();
      return;
    }

    if (_disposed || _speaking || request != _requestId) return;
    if (!available) {
      state = VoiceState.error;
      onError(
        'Распознавание речи недоступно. Проверьте разрешение на микрофон.',
      );
      onDone();
      return;
    }
    if (_localeId == null) {
      state = VoiceState.error;
      onError('Русский язык распознавания не установлен на телефоне.');
      onDone();
      return;
    }

    final session = ++_sessionId;
    state = VoiceState.listening;
    _recognitionWatch
      ..reset()
      ..start();
    _active = true;
    _completed = false;
    _lastPartial = '';
    _onResult = onResult;
    _onPartial = onPartial;
    _onError = onError;
    _onDone = onDone;
    _acceptPartial = acceptPartial;

    _watchdogTimer?.cancel();
    // FIX: watchdog должен быть больше listenFor + pauseFor + запас.
    _watchdogTimer = Timer(_watchdogTimeout, () {
      if (!_isCurrent(session)) return;
      debugPrint('STT WATCHDOG: ending recognition session');
      unawaited(_endTimedSession(session));
    });

    try {
      await _speech.listen(
        onResult: (result) {
          if (!_isCurrent(session)) return;
          final words = result.recognizedWords.trim();
          if (words.isNotEmpty) {
            _lastPartial = words;
            voiceDiagnosticLog(
              'STT ${result.finalResult ? 'FINAL' : 'PARTIAL'}: $words',
            );
            _onPartial?.call(words);

            if (!result.finalResult && _acceptPartial?.call(words) == true) {
              _finishWithText(session, words);
              return;
            }
          }

          if (result.finalResult) {
            if (words.isNotEmpty) {
              _finishWithText(session, words);
            } else {
              _scheduleFinalResult(session);
            }
          }
        },
        listenOptions: stt.SpeechListenOptions(
          localeId: _localeId,
          listenFor: _listenFor,
          pauseFor: _pauseFor,
          partialResults: true,
          onDevice: preferOnDevice,
          listenMode: stt.ListenMode.dictation,
        ),
      );
      diagnosticLog('STT STARTED');
    } catch (error) {
      _finishWithError(session, 'Ошибка запуска микрофона: $error');
    }
  }

  bool _isCurrent(int session) =>
      !_disposed && _active && !_completed && session == _sessionId;

  Future<void> _endTimedSession(int session) => _serialize(() async {
    if (!_isCurrent(session)) return;
    try {
      await _speech.stop();
    } catch (error) {
      debugPrint('STT stop error: $error');
    }
    _scheduleFinalResult(session);
  });

  void _handleEngineError(String message) {
    if (!_active || _completed) return;
    final session = _sessionId;
    if (!_isCurrent(session)) return;
    if (_lastPartial.trim().isNotEmpty) {
      _scheduleFinalResult(session);
    } else {
      _finishWithError(session, 'Распознавание: $message');
    }
  }

  void _scheduleFinalResult(int session) {
    if (!_isCurrent(session)) return;
    _finalResultTimer?.cancel();
    _finalResultTimer = Timer(_finalResultDelay, () {
      if (!_isCurrent(session)) return;
      if (_lastPartial.trim().isNotEmpty) {
        voiceDiagnosticLog('STT FALLBACK: $_lastPartial');
        _finishWithText(session, _lastPartial);
      } else {
        _finishWithError(session, 'Нет распознанной речи (no_match/timeout)');
      }
    });
  }

  // FIX: всегда вызываем onDone, даже если результат потерян из-за новой сессии.
  void _finishWithText(int session, String message) {
    if (!_isCurrent(session)) return;
    state = VoiceState.processing;
    lastRecognitionMs = _recognitionWatch.elapsedMicroseconds / 1000;
    onRecognitionMeasured?.call(lastRecognitionMs);
    _completed = true;
    _active = false;
    _cancelTimers();
    final onResult = _onResult;
    final onDone = _onDone;
    _clearCallbacks();
    unawaited(
      _serialize(() async {
        if (_disposed || session != _sessionId) return;
        await _releaseRecognizer();
        if (_disposed) return;
        if (session == _sessionId) {
          voiceDiagnosticLog('STT RECOGNIZED: $message');
          onResult?.call(message);
        }
        if (session == _sessionId) {
          state = _speaking ? VoiceState.speaking : VoiceState.idle;
          onDone?.call();
        }
      }),
    );
  }

  void _finishWithError(int session, String message) {
    if (!_isCurrent(session)) return;
    state = VoiceState.error;
    _completed = true;
    _active = false;
    _cancelTimers();
    final onError = _onError;
    final onDone = _onDone;
    _clearCallbacks();
    unawaited(
      _serialize(() async {
        if (_disposed || session != _sessionId) return;
        await _releaseRecognizer();
        if (_disposed) return;
        if (session == _sessionId) {
          debugPrint('STT FAILURE: $message');
          onError?.call(message);
        }
        if (session == _sessionId) onDone?.call();
      }),
    );
  }

  Future<void> _releaseRecognizer() async {
    try {
      await _speech.cancel();
    } catch (error) {
      debugPrint('STT cancel error: $error');
    }
  }

  void _cancelTimers() {
    _finalResultTimer?.cancel();
    _finalResultTimer = null;
    _watchdogTimer?.cancel();
    _watchdogTimer = null;
  }

  void _clearCallbacks() {
    _onResult = null;
    _onPartial = null;
    _onError = null;
    _onDone = null;
    _acceptPartial = null;
  }

  Future<void> cancel() {
    ++_requestId;
    ++_sessionId;
    return _serialize(_cancelInternal);
  }

  Future<void> _cancelInternal() async {
    final onDone = _onDone;
    ++_sessionId;
    _active = false;
    _completed = true;
    _lastPartial = '';
    _cancelTimers();
    _clearCallbacks();
    await _releaseRecognizer();
    state = _speaking ? VoiceState.speaking : VoiceState.idle;
    onDone?.call();
  }

  Future<void> dispose() async {
    _disposed = true;
    await cancel();
  }
}
