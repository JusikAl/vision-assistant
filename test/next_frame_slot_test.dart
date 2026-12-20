// The next camera frame is ready when the detector finishes the current one.
import 'dart:async';
import 'dart:io';
import 'dart:isolate';

import 'package:camera/camera.dart';
import 'package:camera_android_camerax/camera_android_camerax.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:navisense/services/live_detection_controller.dart';
import 'package:navisense/services/local_yolo_service.dart';
import 'package:navisense/services/next_frame_slot.dart';

import 'reading_independence_test.dart' show FakeCamera;
import 'test_mode_controller_test.dart' show FakeNative, until;

class ManualStopwatch extends Stopwatch {
  ManualStopwatch(this.now);
  final int Function() now;
  int _from = 0;
  @override
  void start() => _from = now();
  @override
  int get elapsedMicroseconds => (now() - _from) * 1000;
  @override
  Duration get elapsed => Duration(microseconds: elapsedMicroseconds);
}

/// Blocks like a native invoke. `preprocessMs` carries how long the worker
/// had nothing to do before this frame, `postprocessMs` the frame count.
const invokeMs = 135;
void blockingWorker(dynamic init) {
  final commands = ReceivePort();
  final reply = init.replyPort as SendPort;
  reply.send({
    'type': 'ready',
    'port': commands.sendPort,
    'interpreterInitMs': 1,
    'warmupMs': 1,
  });
  final idle = Stopwatch()..start();
  var frames = 0;
  commands.listen((dynamic message) {
    if (message == 'dispose') {
      reply.send({'type': 'disposed'});
      commands.close();
      return;
    }
    final idleMs = idle.elapsedMicroseconds / 1000;
    sleep(const Duration(milliseconds: invokeMs));
    reply.send({
      'type': 'result',
      'id': message.id,
      'ok': true,
      'detections': <Map<String, dynamic>>[],
      'imageWidth': 48,
      'imageHeight': 64,
      'processingMs': invokeMs,
      'yoloMs': invokeMs,
      'preprocessMs': idleMs,
      'postprocessMs': ++frames,
      'inputCopyMs': 0,
      'firstFrame': false,
    });
    idle.reset();
  });
}

/// The phone's camera rate: a frame every 42 ms (24 fps), or 67 ms when the
/// app asks for 15 fps. Like the plugin, it offers every frame to the app
/// first and delivers only the admitted ones.
class SlowCamera extends FakeCamera {
  SlowCamera([this.periodMs = 42]);
  final int periodMs;
  Timer? _frames;
  @override
  Future<void> startImageStream(onLatestImageAvailable onAvailable) async =>
      _frames = Timer.periodic(Duration(milliseconds: periodMs), (_) {
        if (AndroidCameraCameraX.frameAdmission?.call() ?? true) {
          onAvailable(FakeCamera.frame());
        }
      });
  @override
  Future<void> stopImageStream() async => _frames?.cancel();
  @override
  Future<void> dispose() async => _frames?.cancel();
}

void main() {
  final binding = TestWidgetsFlutterBinding.ensureInitialized();

  group('slot', () {
    late int now;
    late NextFrameSlot slot;
    setUp(() {
      now = 0;
      slot = NextFrameSlot(stopwatch: () => ManualStopwatch(() => now));
    });
    void runFrame(int ms) {
      slot.begin();
      now += ms;
      slot.finish();
    }

    test('asks for a frame only near the expected end', () {
      expect(slot.wantsFrame, isFalse); // nothing runs
      slot.begin();
      now += 500;
      expect(slot.wantsFrame, isFalse); // no estimate yet
      slot.finish();
      for (var i = 0; i < 40; i++) {
        runFrame(200);
      }
      slot.begin();
      now += 130;
      expect(slot.wantsFrame, isFalse);
      now += 15;
      expect(slot.wantsFrame, isTrue);
    });

    test('a late detector gets a fresher frame, not a queue', () {
      runFrame(200);
      slot.begin();
      now += 150;
      final first = FakeCamera.frame(), second = FakeCamera.frame();
      slot.put(first, 90);
      expect(slot.wantsFrame, isFalse);
      now += 80;
      expect(slot.wantsFrame, isTrue);
      slot.put(second, 90);
      now += 30;
      final taken = slot.take()!;
      expect(taken.image, same(second));
      expect(taken.arrived.elapsed, const Duration(milliseconds: 30));
      expect(slot.take(), isNull);
    });

    test('a slower camera gets an earlier request', () {
      expect(slot.leadMs, 60); // 24 fps until measured
      slot.cameraFrame();
      for (var i = 0; i < 60; i++) {
        now += 67;
        slot.cameraFrame();
      }
      expect(slot.leadMs, closeTo(85, 0.5)); // 15 fps
      now += 5000; // the camera stalled or restarted
      slot.cameraFrame();
      expect(slot.leadMs, closeTo(85, 0.5));
      for (var i = 0; i < 40; i++) {
        runFrame(200);
      }
      slot.begin();
      now += 110;
      expect(slot.wantsFrame, isFalse);
      now += 10;
      expect(slot.wantsFrame, isTrue);
    });

    test('a frame from a stalled camera or an old run is not analysed', () {
      slot.put(FakeCamera.frame(), 0);
      now += 251;
      expect(slot.take(), isNull);
      slot.put(FakeCamera.frame(), 0);
      slot.clear();
      expect(slot.take(), isNull);
    });
  });

  group('controller', () {
    late Directory base;
    late LiveDetectionController live;
    late SlowCamera camera;
    Map<String, Object?> health = const {};

    setUp(() async {
      base = Directory.systemTemp.createTempSync('next_frame');
      health = {'thermal_status': 0, 'battery_percent': 80, 'charging': true};
      FakeNative(binding.defaultBinaryMessenger, base).enabled = false;
      binding.defaultBinaryMessenger.setMockMethodCallHandler(
        const MethodChannel('navisense/device'),
        (call) async => call.method == 'health' ? health : null,
      );
      final yolo = LocalYoloService(
        modelLoader: () async => ByteData(1),
        workerEntryPoint: blockingWorker,
      );
      live = LiveDetectionController(yolo: yolo)..start();
      await until(() => live.wakeListening, 'the wake word listens');
      live.cameraController = camera = SlowCamera();
      live.setOfflineOnly(true);
    });
    tearDown(() async {
      await live.stopDetection();
      await camera.dispose();
      live.dispose();
      await Future<void>.delayed(const Duration(milliseconds: 200));
      for (var i = 0; i < 20 && base.existsSync(); i++) {
        try {
          base.deleteSync(recursive: true);
        } on FileSystemException {
          await Future<void>.delayed(const Duration(milliseconds: 50));
        }
      }
    });

    /// Idle time before each result of a run, without the first three: the
    /// slot has no estimate of the duration yet.
    Future<List<double>> idleTimes(int count) async {
      final idle = <double>[];
      DateTime? seen;
      void collect() {
        if (live.lastResult == null || live.lastResult == seen) return;
        seen = live.lastResult;
        idle.add(live.offlinePreprocessMs);
      }

      live.addListener(collect);
      await live.startDetection();
      await until(() => idle.length >= count + 3, 'results arrive');
      live.removeListener(collect);
      return idle.skip(3).toList()..sort();
    }

    test('the detector does not wait for the camera', () async {
      final idle = await idleTimes(12);
      printOnFailure('idle ms: $idle');
      expect(idle[idle.length ~/ 2], lessThan(12));
    });

    test('nor for a camera at 15 fps', () async {
      live.cameraController = camera = SlowCamera(67);
      final idle = await idleTimes(12);
      printOnFailure('idle ms: $idle');
      expect(idle[idle.length ~/ 2], lessThan(12));
    });

    test('a hot phone keeps the pause between frames', () async {
      health = {'thermal_status': 3, 'battery_percent': 80, 'charging': true};
      final idle = await idleTimes(12);
      printOnFailure('idle ms: $idle');
      expect(idle[idle.length ~/ 2], greaterThan(30)); // 200 ms between frames
    });

    test('also when only the battery shows the heat', () async {
      health = {
        'thermal_status': 0,
        'battery_celsius': 44.5,
        'battery_percent': 80,
        'charging': true,
      };
      final idle = await idleTimes(12);
      printOnFailure('idle ms: $idle');
      expect(idle[idle.length ~/ 2], greaterThan(30));
    });

    test('Stop starts nothing more and Start works again', () async {
      await idleTimes(3);
      await live.stopDetection();
      await Future<void>.delayed(const Duration(milliseconds: 2 * invokeMs));
      final done = live.offlinePostprocessMs;
      await Future<void>.delayed(const Duration(milliseconds: 2 * invokeMs));
      expect(live.offlinePostprocessMs, done);
      expect((live.running, live.waitingForResponse), (false, false));
      expect(await idleTimes(3), hasLength(greaterThanOrEqualTo(3)));
    });
  });
}
