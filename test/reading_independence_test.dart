// «Прочитай» in the real controller: the camera, the native side and the
// network are replaced. Any network request hangs forever, as on a street
// with a connection that does not answer.
import 'dart:async';
import 'dart:io';

import 'package:camera/camera.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:navisense/services/cloud_access.dart';
import 'package:navisense/services/live_detection_controller.dart';
import 'package:navisense/services/test_session/test_mode.dart';
import 'package:navisense/services/text_reader.dart';
import 'package:navisense/services/vlm_service.dart';

import 'test_mode_controller_test.dart' show FakeNative, until;

class HangingNetwork extends HttpOverrides {
  final requests = <Uri>[];
  @override
  HttpClient createHttpClient(SecurityContext? context) => _HangingClient(this);
}

class _HangingClient implements HttpClient {
  _HangingClient(this.network);
  final HangingNetwork network;
  @override
  Future<HttpClientRequest> openUrl(String method, Uri url) {
    network.requests.add(url);
    return Completer<HttpClientRequest>().future;
  }

  @override
  void close({bool force = false}) {}
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

/// Streams one textured frame every 20 ms while it is asked to.
class FakeCamera implements CameraController {
  FakeCamera();
  static const description_ = CameraDescription(
    name: '0',
    lensDirection: CameraLensDirection.back,
    sensorOrientation: 90,
  );
  Timer? _timer;
  int starts = 0, stops = 0;

  /// How long the camera needs to deliver its first frame.
  Duration warmUp = Duration.zero;

  static CameraImage frame() {
    const width = 64, height = 48;
    // ignore: deprecated_member_use
    return CameraImage.fromPlatformData({
      'format': 17,
      'width': width,
      'height': height,
      'planes': [
        {
          'bytes': Uint8List.fromList([
            for (var i = 0; i < width * height * 3 ~/ 2; i++) (i * 37) % 256,
          ]),
          'bytesPerRow': width,
          'bytesPerPixel': 1,
          'width': width,
          'height': height,
        },
      ],
    });
  }

  @override
  CameraDescription get description => description_;
  @override
  CameraValue get value =>
      const CameraValue.uninitialized(description_).copyWith(
        isInitialized: true,
        isStreamingImages: _timer != null,
        previewSize: const Size(64, 48),
      );
  @override
  Future<void> startImageStream(onLatestImageAvailable onAvailable) async {
    if (_timer != null) throw CameraException('already streaming', null);
    starts++;
    final started = Stopwatch()..start();
    _timer = Timer.periodic(const Duration(milliseconds: 20), (_) {
      if (started.elapsed >= warmUp) onAvailable(frame());
    });
  }

  @override
  Future<void> stopImageStream() async {
    if (_timer == null) throw CameraException('not streaming', null);
    stops++;
    _timer!.cancel();
    _timer = null;
  }

  @override
  Future<void> dispose() async => _timer?.cancel();
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

void main() {
  final binding = TestWidgetsFlutterBinding.ensureInitialized();
  late Directory base;
  late FakeNative native;
  late FakeCamera camera;
  late HangingNetwork network;
  late LiveDetectionController live;
  late List<MethodCall> ocr;
  MockStreamHandlerEventSink? compass;
  var pitch = 0.0;

  const answer = 'Прочитано: «АПТЕКА 24».';
  const bus = 'Похоже, автобус номер 24, проверьте.';

  setUp(() async {
    base = Directory.systemTemp.createTempSync('reading');
    network = HangingNetwork();
    HttpOverrides.global = network;
    ocr = [];
    pitch = 0;
    final messenger = binding.defaultBinaryMessenger;
    native = FakeNative(messenger, base);
    messenger
      ..setMockMethodCallHandler(const MethodChannel('navisense/ocr'), (
        call,
      ) async {
        ocr.add(call);
        return call.method == 'read'
            ? {
                'lines': [
                  {'text': 'АΠТЕКА 24', 'width': 200.0, 'height': 30.0},
                ],
              }
            : null;
      })
      ..setMockStreamHandler(
        const EventChannel('navisense/compass/events'),
        MockStreamHandler.inline(
          onListen: (_, sink) {
            compass = sink;
            sink.success({'pitch': pitch, 'roll': 20.0, 'accuracy': 3});
          },
          onCancel: (_) => compass = null,
        ),
      );
    final cloud = CloudAccess(
      baseUrl: 'https://navi.example/',
      store: MemoryCloudTokenStore('navi_abcdefghijklmnopqrstuvwxyz012345'),
    );
    live = LiveDetectionController(cloud: cloud)..start();
    await until(() => live.wakeListening, 'the wake word listens');
    await until(() => live.cloudDescription, 'the device key is loaded');
    live.cameraController = camera = FakeCamera();
  });

  tearDown(() async {
    live.running = false;
    live.dispose();
    await Future<void>.delayed(const Duration(milliseconds: 100));
    HttpOverrides.global = null;
    for (var i = 0; i < 20 && base.existsSync(); i++) {
      try {
        base.deleteSync(recursive: true);
      } on FileSystemException {
        await Future<void>.delayed(const Duration(milliseconds: 50));
      }
    }
  });

  List<MethodCall> reads() => [
    for (final call in ocr)
      if (call.method == 'read') call,
  ];

  /// Detection runs: the camera streams into the pipeline.
  Future<void> detect() async {
    await camera.startImageStream(live.processFrame);
    live.running = true;
  }

  Future<void> hungDescription() async {
    unawaited(live.describeEnvironment());
    await until(() => network.requests.isNotEmpty, 'the request is sent');
    expect(live.vlm.state, VlmState.processing);
  }

  test('with detection off the camera gives one picture and stops', () async {
    expect(await live.readText(), answer);
    expect(reads().single.arguments['roll'], 20.0);
    expect((reads().single.arguments['jpeg'] as Uint8List).length, isPositive);
    expect(native.spoken, ['Читаю, подождите', answer]);
    await until(() => camera.stops == 1, 'the camera stops');
    expect(camera.starts, 1);
    expect(compass, isNull); // the sensor is released
    expect(network.requests, isEmpty);
    // Again: the camera was left as it was found.
    expect(await live.whichBus(), bus);
    expect(network.requests, isEmpty);
  });

  test('a camera that starts slowly still gives its picture', () async {
    camera.warmUp = const Duration(milliseconds: 2500);
    expect(await live.readText(), answer);
    expect(native.spoken, isNot(contains(TextReader.noPicture)));
  });

  test('a camera that looks down at a table has no known tilt', () async {
    pitch = -80;
    expect(await live.readText(), answer);
    expect(reads().single.arguments['roll'], isNull);
  });

  test('with detection on the running stream is used', () async {
    await detect();
    expect(await live.readText(), answer);
    expect((camera.starts, camera.stops), (1, 0));
    expect(network.requests, isEmpty);
  });

  test('a hung description gives way to reading', () async {
    await detect();
    await hungDescription();
    expect(await live.readText(), answer);
    expect(live.vlm.state, VlmState.cancelled);
    expect(native.spoken.last, answer);
    expect(network.requests, hasLength(1)); // the description's own request
  });

  test('a description asked for while reading replaces it', () async {
    await detect();
    final gate = Completer<Object?>();
    binding.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('navisense/ocr'),
      (call) => gate.future,
    );
    final reading = live.readText();
    await until(() => live.reader.statusText.isNotEmpty, 'reading');
    await hungDescription();
    expect(await reading, isNull);
    gate.complete({'lines': []});
    live.cancelEnvironmentDescription();
    expect(native.spoken, isNot(contains('Текста не видно.')));
  });

  test('two quick requests: only the second is answered', () async {
    final first = live.readText();
    final second = live.whichBus();
    expect(await first, isNull);
    expect(await second, bus);
    expect(native.spoken, isNot(contains(answer)));
  });

  test('no camera: the reason is said', () async {
    live.cameraController = null;
    expect(await live.readText(), isNull);
    expect(native.spoken.single, startsWith('Камера не готова'));
  });

  test('by voice: «прочитай» while «опиши окружение» hangs', () async {
    await until(() => live.testMode.enabled, 'the test mode');
    await detect();
    void say(String phrase) {
      native.heard = phrase;
      native.wake!.success({
        'type': 'detected',
        'score': .95,
        'elapsed_ms': 775000,
      });
    }

    say('опиши окружение');
    await until(() => network.requests.isNotEmpty, 'the request is sent');
    await until(() => live.wakeListening, 'the wake word listens meanwhile');
    expect(live.processingVoiceCommand, isFalse);
    expect(live.vlm.state, VlmState.processing);
    say('прочитай');
    await until(() => native.spoken.contains(answer), 'the sign is read');
    await until(
      () => !live.processingVoiceCommand && live.wakeListening,
      'the command ended',
    );
    expect(network.requests, hasLength(1));
    final TestMode mode = live.testMode;
    expect(
      [
        for (final row in mode.session!.voice.rows)
          (row.matchedCommand, row.source, row.error),
      ],
      [
        ('describeEnvironment', 'none', 'vlm_cancelled'),
        ('readText', 'ocr', ''),
      ],
    );
    expect(mode.session!.voice.rows.last.speechStartMs, isNotNull);
  });
}
