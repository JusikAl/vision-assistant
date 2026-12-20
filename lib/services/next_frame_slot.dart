import 'package:camera/camera.dart';

/// A camera frame waiting for the detector, with the time since it arrived.
class QueuedFrame {
  QueuedFrame(this.image, this.rotation, this.arrived);
  final CameraImage image;
  final int rotation;

  /// Started when the frame arrived, so the age reported with its result
  /// includes the time it waited here.
  final Stopwatch arrived;
}

/// Keeps the next camera frame ready while the detector works on the current
/// one. Without it the detector stands idle after every result until the next
/// camera frame is delivered and converted: about 40 ms of every 240 ms on the
/// phone (build/speed_matrix, 2026-12-20).
///
/// Only one frame is held, and only near the expected end of the running one:
/// a frame taken too early would be old by the time it is analysed, and each
/// frame costs a conversion.
class NextFrameSlot {
  NextFrameSlot({Stopwatch Function()? stopwatch})
    : _newStopwatch = stopwatch ?? Stopwatch.new;

  /// NV21 conversion and delivery of one frame.
  static const _conversionMs = 18.0;

  /// A longer gap between camera frames is a stall or a restart, not the
  /// camera rate.
  static const _maxIntervalMs = 200.0;

  /// A held frame older than this is replaced by the next camera frame when
  /// the detector takes longer than expected: every frame at 15 fps, every
  /// second one at 24 or 30 fps.
  static const refreshAfter = Duration(milliseconds: 60);

  /// Never analysed when older than this (the camera stalled): the detector
  /// then waits for a live frame as it would without the slot.
  static const maxAge = Duration(milliseconds: 250);

  final Stopwatch Function() _newStopwatch;
  Stopwatch? _running;
  Stopwatch? _sinceCameraFrame;
  double? _expectedMs;
  double _intervalMs = 42; // 24 fps until measured
  QueuedFrame? _next;

  /// How long before the expected end a frame is taken: one camera interval,
  /// so that at least one frame falls into it, plus its conversion.
  double get leadMs => _intervalMs + _conversionMs;

  /// Every frame the camera offers, also the dropped ones: the camera slows
  /// down by itself in the dark, so its rate is measured, not assumed.
  void cameraFrame() {
    final since = _sinceCameraFrame;
    _sinceCameraFrame = _newStopwatch()..start();
    if (since == null) return;
    final ms = since.elapsedMicroseconds / 1000;
    if (ms <= _maxIntervalMs) _intervalMs = _intervalMs * 0.9 + ms * 0.1;
  }

  /// The detector started a frame.
  void begin() => _running = _newStopwatch()..start();

  /// The detector finished it; the duration feeds the next estimate.
  void finish() {
    final running = _running;
    if (running == null) return;
    _running = null;
    final ms = running.elapsedMicroseconds / 1000;
    final before = _expectedMs;
    _expectedMs = before == null ? ms : before * 0.8 + ms * 0.2;
  }

  /// Whether a frame delivered now is worth converting and keeping.
  bool get wantsFrame {
    final running = _running, expected = _expectedMs;
    if (running == null || expected == null) return false;
    if (running.elapsedMicroseconds / 1000 < expected - leadMs) return false;
    final held = _next;
    return held == null || held.arrived.elapsed >= refreshAfter;
  }

  void put(CameraImage image, int rotation) =>
      _next = QueuedFrame(image, rotation, _newStopwatch()..start());

  /// The held frame, or null when there is none fresh enough.
  QueuedFrame? take() {
    final held = _next;
    _next = null;
    return held == null || held.arrived.elapsed > maxAge ? null : held;
  }

  /// Detection stopped or changed mode: nothing may start from the old run.
  /// The duration estimate stays, the model is the same.
  void clear() {
    _next = null;
    _running = null;
  }
}
