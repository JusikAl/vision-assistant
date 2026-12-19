import 'dart:async';
import 'dart:isolate';

import 'package:camera/camera.dart';

import 'frame_encoder.dart';
import 'jpeg_crop.dart';
import 'vlm_service.dart';

/// Hands one fresh camera frame to a scene description or to the text reader
/// (each has its own grabber) without blocking the detection pipeline: the
/// request waits for the next frame (or takes one younger than 250 ms),
/// encodes it as JPEG and, for «какой автобус», crops it to the bus that YOLO
/// found.
class VlmFrameGrabber {
  VlmFrameGrabber({
    required this.encoder,
    required this.canCapture,
    required this.running,
    required this.sensorOrientation,
    required this.activeTask,
    required this.busBox,
    this.objects,
    this.evidence,
    this.timeout = const Duration(seconds: 2),
  });

  final FrameEncoder encoder;

  /// Alive and the camera is streaming (for a description: detecting too).
  final bool Function() canCapture;
  final bool Function() running;
  final int Function() sensorOrientation;
  final VlmTask Function() activeTask;

  /// Largest fresh YOLO box of a bus, or null.
  final NormalizedBox? Function() busBox;

  /// Confirmed detector objects at capture time, sent with a description.
  final List<ObjectHint> Function()? objects;

  /// Detector classes seen around capture time (null: no detector data); a
  /// description is checked against them.
  final Set<String>? Function()? evidence;

  /// Longest wait for a frame and its JPEG.
  final Duration timeout;

  static const _maxAge = Duration(milliseconds: 250);

  Completer<VlmFrame>? _request;

  /// A request waits for a camera frame.
  bool get wantsFrame => _request != null;
  CameraImage? _latest;
  DateTime? _latestAt, _requestedAt;
  int _epoch = 0;

  Future<VlmFrame> capture() async {
    _requestedAt = DateTime.now().toUtc();
    final token = ++_epoch;
    await encoder.start();
    if (token != _epoch || !canCapture()) {
      throw StateError('Camera is not streaming');
    }
    final request = Completer<VlmFrame>();
    _request = request;
    final latest = _latest, captured = _latestAt;
    if (latest != null &&
        captured != null &&
        DateTime.now().toUtc().difference(captured) < _maxAge) {
      _offer(latest, capturedAt: captured);
    }
    try {
      return await request.future.timeout(timeout);
    } finally {
      if (identical(_request, request)) _request = null;
    }
  }

  /// Every camera frame passes here; at most one is encoded per request.
  void onFrame(CameraImage frame) {
    _latest = frame;
    _latestAt = DateTime.now().toUtc();
    _offer(frame);
  }

  void cancel() {
    _latest = null;
    _latestAt = null;
    ++_epoch;
    final pending = _request;
    _request = null;
    if (pending != null && !pending.isCompleted) {
      pending.completeError(StateError('Capture cancelled'));
    }
  }

  void _offer(CameraImage frame, {DateTime? capturedAt}) {
    final request = _request;
    if (request == null ||
        request.isCompleted ||
        !running() ||
        encoder.isBusy) {
      return;
    }
    _request = null;
    final captured = capturedAt ?? DateTime.now().toUtc();
    final acquisitionMs = _requestedAt == null
        ? 0.0
        : DateTime.now().toUtc().difference(_requestedAt!).inMicroseconds /
              1000;
    final sensor = sensorOrientation();
    final rotation = frame.width > frame.height
        ? (sensor % 360 + 360) % 360
        : 0;
    final watch = Stopwatch()..start();
    final task = activeTask();
    // Text and bus numbers need detail; a scene description does not.
    final maxDimension = task == VlmTask.describe ? 640 : 1280;
    final crop = task == VlmTask.bus ? busBox() : null;
    final hints = task == VlmTask.describe
        ? objects?.call() ?? const <ObjectHint>[]
        : const <ObjectHint>[];
    final seen = task == VlmTask.describe ? evidence?.call() : null;
    unawaited(
      encoder
          .encode(frame, rotation, maxDimension: maxDimension)
          .then((jpeg) async {
            if (crop == null) return jpeg;
            try {
              return await Isolate.run(() => cropJpeg(jpeg, crop));
            } catch (_) {
              return jpeg; // The whole frame still shows the bus.
            }
          })
          .then(
            (jpeg) {
              if (!request.isCompleted) {
                request.complete(
                  VlmFrame(
                    jpeg,
                    captured,
                    acquisitionMs: acquisitionMs,
                    preprocessingMs: watch.elapsedMicroseconds / 1000,
                    task: task,
                    objects: hints,
                    evidence: seen == null ? null : {...seen},
                  ),
                );
              }
            },
            onError: (Object error, StackTrace stack) {
              if (!request.isCompleted) request.completeError(error, stack);
            },
          ),
    );
  }
}
