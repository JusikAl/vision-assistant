import 'dart:async';
import 'dart:isolate';

import 'package:camera/camera.dart';
import 'package:flutter/foundation.dart';

import 'nv21_jpeg_encoder.dart';

// ==========================================
// FRAME ENCODER ISOLATE
// ==========================================

void _encoderIsolateEntry(SendPort mainPort) {
  final receivePort = ReceivePort();

  mainPort.send(receivePort.sendPort);

  receivePort.listen((dynamic message) {
    try {
      final job = message as List<dynamic>;

      final data = (job[0] as TransferableTypedData)
          .materialize()
          .asUint8List();

      final width = job[1] as int;
      final height = job[2] as int;
      final stride = job[3] as int;
      final rotation = job[4] as int;

      final maxDimension = job[5] as int;

      final jpeg = encodeNv21Jpeg(
        data,
        width,
        height,
        stride,
        rotation,
        maxDimension: maxDimension,
      );

      mainPort.send([
        true,
        TransferableTypedData.fromList([jpeg]),
      ]);
    } catch (error) {
      mainPort.send([false, error.toString()]);
    }
  });
}

// ==========================================
// FRAME ENCODER
// ==========================================

class FrameEncoder {
  FrameEncoder({
    @visibleForTesting this.workerEntryPoint = _encoderIsolateEntry,
    this.startupTimeout = const Duration(seconds: 5),
    this.encodeTimeout = const Duration(seconds: 5),
  });
  final void Function(SendPort) workerEntryPoint;
  final Duration startupTimeout, encodeTimeout;
  Isolate? _isolate;
  ReceivePort? _receivePort;
  StreamSubscription<dynamic>? _receiveSubscription;
  ReceivePort? _errorPort;
  StreamSubscription<dynamic>? _errorSubscription;
  Completer<SendPort>? _ready;

  SendPort? _sendPort;
  Completer<Uint8List>? _pending;
  Future<void>? _starting;

  bool _disposed = false;
  bool get isBusy => _pending != null;

  Future<void> start() {
    if (_disposed) {
      return Future.error(StateError('Encoder already disposed'));
    }

    if (_sendPort != null) return Future.value();
    return _starting ??= _initialize().whenComplete(() => _starting = null);
  }

  Future<void> _initialize() async {
    final ready = Completer<SendPort>();
    _ready = ready;
    final handshake = ready.future.timeout(startupTimeout);
    handshake
        .ignore(); // Disposal/errors may arrive while Isolate.spawn awaits.

    _receivePort = ReceivePort();

    _receiveSubscription = _receivePort!.listen((dynamic message) {
      if (message is SendPort) {
        if (!ready.isCompleted) {
          ready.complete(message);
        }
        return;
      }

      if (message is List && message.length == 2) {
        final request = _pending;
        _pending = null;

        if (request == null || request.isCompleted) {
          return;
        }

        if (message[0] == true) {
          request.complete(
            (message[1] as TransferableTypedData).materialize().asUint8List(),
          );
        } else {
          request.completeError(StateError(message[1].toString()));
        }
      }
    });

    _errorPort = ReceivePort();
    _errorSubscription = _errorPort!.listen((dynamic error) {
      _close(
        StateError(
          error == null
              ? 'Encoder worker exited'
              : 'Encoder worker failed: $error',
        ),
      );
    });
    try {
      final isolate = await Isolate.spawn<SendPort>(
        workerEntryPoint,
        _receivePort!.sendPort,
        onError: _errorPort!.sendPort,
        onExit: _errorPort!.sendPort,
      );
      if (_disposed || _receivePort == null) {
        isolate.kill(priority: Isolate.immediate);
        throw StateError('Encoder closed during initialization');
      }
      _isolate = isolate;
      _sendPort = await handshake;
    } catch (_) {
      _close(StateError('Encoder initialization failed'));
      rethrow;
    } finally {
      _ready = null;
    }
  }

  Future<Uint8List> encode(
    CameraImage frame,
    int rotation, {
    int maxDimension = 960,
  }) {
    if (_disposed || _sendPort == null || _pending != null) {
      return Future.error(StateError('Encoder is unavailable'));
    }

    if (frame.format.group != ImageFormatGroup.nv21 ||
        frame.planes.length != 1) {
      return Future.error(UnsupportedError('Expected single-plane NV21'));
    }

    final pending = Completer<Uint8List>();
    _pending = pending;

    try {
      final plane = frame.planes.first;

      final payload = TransferableTypedData.fromList([plane.bytes]);

      _sendPort!.send([
        payload,
        frame.width,
        frame.height,
        plane.bytesPerRow,
        rotation,
        maxDimension,
      ]);
    } catch (error, stackTrace) {
      _pending = null;
      pending.completeError(error, stackTrace);
    }

    return pending.future.timeout(
      encodeTimeout,
      onTimeout: () {
        final error = TimeoutException(
          'JPEG encoding timed out',
          encodeTimeout,
        );
        _close(error);
        throw error;
      },
    );
  }

  void _close(Object error) {
    final ready = _ready;
    if (ready != null && !ready.isCompleted) ready.completeError(error);
    final pending = _pending;
    _pending = null;

    if (pending != null && !pending.isCompleted) {
      pending.completeError(error);
    }

    unawaited(_receiveSubscription?.cancel());
    _receivePort?.close();
    unawaited(_errorSubscription?.cancel());
    _errorPort?.close();

    _isolate?.kill(priority: Isolate.immediate);
    _sendPort = null;
    _isolate = null;
    _receivePort = null;
    _receiveSubscription = null;
    _errorPort = null;
    _errorSubscription = null;
  }

  void dispose() {
    if (_disposed) return;
    _disposed = true;
    _close(StateError('Encoder disposed'));
  }
}
