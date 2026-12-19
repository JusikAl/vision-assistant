import 'dart:async';

enum WatchdogEvent { stalled, stillStalled, recovered, resumed }

/// Says out loud when detection silently stops producing results
/// (hung inference, camera stream stopped, thermal throttling).
///
/// The WebSocket path already falls back to offline after 3 s without a
/// reply (10 s for a connection's first frame) and a hung on-device model is
/// restarted after 30 s; this says so out loud in every mode meanwhile.
class DetectionWatchdog {
  DetectionWatchdog({
    required this.onEvent,
    DateTime Function()? clock,
    this.stallAfter = const Duration(seconds: 4),
    this.repeatEvery = const Duration(seconds: 15),
    this.checkEvery = const Duration(seconds: 1),
  }) : _clock = clock ?? DateTime.now;

  final void Function(WatchdogEvent event) onEvent;
  final Duration stallAfter;
  final Duration repeatEvery;
  final Duration checkEvery;
  final DateTime Function() _clock;

  Timer? _timer;
  DateTime? _lastResult;
  DateTime? _lastAlert;
  bool _stalled = false, _suspended = false, _resumed = false;

  bool get isRunning => _timer != null;
  bool get isStalled => _stalled;

  /// Call when detection starts; the grace period counts from now.
  void start() {
    stop();
    _lastResult = _clock();
    _timer = Timer.periodic(checkEvery, (_) => check());
  }

  void stop() {
    _timer?.cancel();
    _timer = null;
    _stalled = _suspended = _resumed = false;
    _lastAlert = null;
  }

  /// The app left the screen: Android stops the camera, so missing results
  /// are expected and must not be reported as a hang every [repeatEvery].
  void suspend() {
    if (_timer == null) return;
    stop();
    _suspended = true;
  }

  /// Back on screen: the grace period starts again, and the first result is
  /// reported as [WatchdogEvent.resumed].
  void resume() {
    if (!_suspended) return;
    start();
    _resumed = true;
  }

  /// Call for every accepted detection result (any mode).
  void resultReceived() {
    _lastResult = _clock();
    if (_timer == null || (!_stalled && !_resumed)) return;
    final event = _resumed ? WatchdogEvent.resumed : WatchdogEvent.recovered;
    _stalled = _resumed = false;
    _lastAlert = null;
    onEvent(event);
  }

  /// Visible for tests; normally driven by the periodic timer.
  void check() {
    final last = _lastResult;
    if (_timer == null || last == null) return;
    final now = _clock();
    if (now.difference(last) < stallAfter) return;
    if (!_stalled) {
      _stalled = true;
      _lastAlert = now;
      onEvent(WatchdogEvent.stalled);
    } else if (now.difference(_lastAlert!) >= repeatEvery) {
      _lastAlert = now;
      onEvent(WatchdogEvent.stillStalled);
    }
  }

  void dispose() => stop();

  /// Said once when the app leaves the screen while detection runs.
  static const backgroundMessage =
      'Внимание. Предупреждения остановлены: '
      'приложение свёрнуто или экран выключен.';

  static String messageFor(WatchdogEvent event) => switch (event) {
    WatchdogEvent.recovered ||
    WatchdogEvent.resumed => 'Обнаружение снова работает.',
    _ => 'Внимание. Обнаружение не отвечает. Будьте осторожны.',
  };
}
