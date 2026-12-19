import 'diagnostic_log.dart';

import 'dart:async';

import 'package:flutter/services.dart';

abstract interface class WakeWordBackend {
  Stream<Map<String, dynamic>> get events;
  Future<Map<String, dynamic>> initialize();
  Future<void> start();
  Future<void> stop();

  /// See [WakeWordService.muteForSpeech].
  Future<bool> mute(bool muted);
}

class NativeWakeWordBackend implements WakeWordBackend {
  static const channel = MethodChannel('navigation/vosk');
  static const eventChannel = EventChannel('navigation/wake/events');
  @override
  Stream<Map<String, dynamic>> get events => eventChannel
      .receiveBroadcastStream()
      .map((event) => Map<String, dynamic>.from(event as Map));
  @override
  Future<Map<String, dynamic>> initialize() async => Map<String, dynamic>.from(
    await channel.invokeMethod('wakeInitialize') as Map,
  );
  @override
  Future<void> start() => channel.invokeMethod('wakeStart');
  @override
  Future<void> stop() => channel.invokeMethod('wakeStop');
  @override
  Future<bool> mute(bool muted) async =>
      await channel.invokeMethod<bool>('wakeMute', {'muted': muted}) ?? false;
}

/// Android owns the single PCM source and hands it directly to Vosk.
class WakeWordService {
  WakeWordService({WakeWordBackend? backend})
    : _backend = backend ?? NativeWakeWordBackend() {
    _subscription = _backend.events.listen(
      _event,
      onError: (Object error) => _error(error),
    );
  }
  final WakeWordBackend _backend;
  late final StreamSubscription<Map<String, dynamic>> _subscription;
  Future<void>? _initialization, _starting;
  Future<void> _stopping = Future.value();
  Future<void> Function()? _onDetected;
  void Function(Object)? _onError;
  void Function()? onChanged;
  void Function(double)? onInferenceMeasured;
  void Function()? onActivation;

  /// The last accepted activation: `score` and `elapsed_ms`
  /// (SystemClock.elapsedRealtime), for the field-test log.
  Map<String, dynamic>? lastDetection;
  void Function(double peak, double rms)? onSignalMeasured;
  bool retryableError = false;
  Map<String, dynamic>? metadata;
  String? lastError;
  bool _disposed = false, _listening = false, _handoff = false;
  int _epoch = 0;
  bool get isListening => _listening;

  Future<void> initialize() => _initialization ??= _load();
  Future<void> _load() async {
    try {
      metadata = await _backend.initialize();
    } catch (_) {
      _initialization = null;
      rethrow;
    }
  }

  Future<void> start({
    required Future<void> Function() onDetected,
    void Function(Object error)? onError,
  }) {
    if (_disposed || _listening || _handoff) return Future.value();
    _onDetected = onDetected;
    _onError = onError;
    return _starting ??= _start(_epoch).whenComplete(() => _starting = null);
  }

  Future<void> _start(int epoch) async {
    var modelsReady = false;
    try {
      await _stopping;
      await initialize();
      modelsReady = true;
      if (_disposed || epoch != _epoch) return;
      await _backend.start();
      if (_disposed || epoch != _epoch) return;
      _listening = true;
      lastError = null;
      retryableError = false;
      onChanged?.call();
    } catch (error) {
      if (!_disposed && epoch == _epoch) {
        _error(
          error,
          retryable:
              modelsReady &&
              !(error is PlatformException && error.code == 'permission'),
        );
      }
    }
  }

  void _event(Map<String, dynamic> event) {
    if (_disposed) return;
    switch (event['type']) {
      case 'detected':
        if (!_listening || _handoff) return;
        diagnosticLog('OWW DETECTED score=${event['score']}');
        _listening = false;
        _handoff = true;
        lastDetection = event;
        onActivation?.call();
        onChanged?.call();
        // Do not stop AudioRecord: native worker keeps the command's pre-roll.
        unawaited(
          Future.sync(() => _onDetected?.call())
              .catchError((Object e) {
                _error(e);
              })
              .whenComplete(() => _handoff = false),
        );
      case 'error':
        _error(
          StateError(event['message']?.toString() ?? 'Ошибка микрофона'),
          retryable: true,
        );
      case 'metrics':
        onInferenceMeasured?.call((event['inference_ms'] as num).toDouble());
        if (event['peak_score'] is num && event['rms'] is num) {
          onSignalMeasured?.call(
            (event['peak_score'] as num).toDouble(),
            (event['rms'] as num).toDouble(),
          );
        }
    }
  }

  void _error(Object error, {bool retryable = false}) {
    if (_disposed) return;
    _listening = false;
    retryableError = retryable;
    lastError =
        'Активация «Эй, Нави» недоступна. Используйте кнопки управления.';
    _onError?.call(error);
    onChanged?.call();
  }

  /// Speech without releasing the microphone: the running listener keeps
  /// recording and drops detections while [muted] and for ~2 s after (until
  /// the speech has left the model's window), so speech never waits for the
  /// recorder to close and no restart follows it. True when the listener took
  /// it (for an unmute: still listens); false when there is none or it is
  /// handing audio to a command: then [stop] and [start] as before.
  Future<bool> muteForSpeech(bool muted) async {
    if (_disposed || (muted && (!_listening || _handoff))) return false;
    try {
      return await _backend.mute(muted);
    } catch (_) {
      diagnosticLog('OWW MUTE FAILED muted=$muted');
      return false;
    }
  }

  Future<void> stop() {
    ++_epoch;
    _listening = false;
    onChanged?.call();
    final next = _stopping.then((_) => _backend.stop());
    _stopping = next.catchError((Object _) {});
    return next;
  }

  Future<void> dispose() async {
    if (_disposed) return;
    _disposed = true;
    onChanged = null;
    await stop();
    await _starting;
    await _subscription.cancel();
  }
}

/// What speech does with the wake listener. A listener that only listens is
/// muted ([WakeWordService.muteForSpeech]): the phrase starts at once and
/// listening goes on after it. Otherwise it is stopped and, after speech,
/// started again, as before.
class WakeSpeechHandoff {
  WakeSpeechHandoff(this._wake);
  final WakeWordService _wake;
  bool _muted = false;

  /// Speech holds the muted listener (not a stopped one).
  bool get muted => _muted;

  /// [canMute]: nothing else (a command, the recognizer) uses the audio.
  Future<void> begin({required bool canMute}) async {
    _muted = canMute && await _wake.muteForSpeech(true);
    if (!_muted) await _wake.stop();
  }

  /// After speech: true when the listener goes on; false when it must be
  /// started again (it was stopped, or stopped meanwhile).
  Future<bool> end() async {
    final muted = _muted;
    _muted = false;
    return muted && await _wake.muteForSpeech(false);
  }
}
