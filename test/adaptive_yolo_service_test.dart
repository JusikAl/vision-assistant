import 'dart:async';
import 'dart:io';
import 'dart:isolate';

import 'package:camera/camera.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:navisense/services/adaptive_yolo_service.dart';
import 'package:navisense/services/local_yolo_service.dart';
import 'package:navisense/services/yolo_engine_race.dart';
import 'package:navisense/services/yolo_engine_record.dart';

// The real service, isolates and record file; only the native engines are
// replaced. The fake ones name themselves in the result.
void _answer(dynamic init, String engine, int ms, {int failAfter = 1 << 30}) {
  final commands = ReceivePort();
  final reply = init.replyPort as SendPort;
  reply.send({
    'type': 'ready',
    'port': commands.sendPort,
    'interpreterInitMs': 1,
    'warmupMs': 2,
    'engine': engine,
  });
  var frames = 0;
  commands.listen((dynamic message) {
    if (message == 'dispose') {
      reply.send({'type': 'disposed'});
      commands.close();
      return;
    }
    final ok = ++frames <= failAfter;
    Timer(Duration(milliseconds: ms), () {
      reply.send({
        'type': 'result',
        'id': message.id,
        'ok': ok,
        'error': 'GPU lost',
        'stack': '',
        'detections': <Map<String, dynamic>>[],
        'imageWidth': 4,
        'imageHeight': 2,
        'processingMs': ms,
        'yoloMs': ms,
        'preprocessMs': 0,
        'postprocessMs': 0,
        'inputCopyMs': 0,
      });
    });
  });
}

void cpuWorker(dynamic init) => _answer(init, 'xnnpack', 24);
void fastGpu(dynamic init) => _answer(init, 'gpu', 4);
void slowGpu(dynamic init) => _answer(init, 'gpu', 60);
void failingGpu(dynamic init) => _answer(init, 'gpu', 4, failAfter: 3);

void _refuse(dynamic init, {String? check}) =>
    (init.replyPort as SendPort).send({
      'type': 'init_error',
      'checkFailed': ?check,
      'error': 'no OpenCL',
      'stack': '',
    });
void wrongGpu(dynamic init) => _refuse(init, check: 'confidence error 0.4');
void missingGpu(dynamic init) => _refuse(init);

/// Accepts a frame and never answers.
void stuckGpu(dynamic init) {
  final port = ReceivePort();
  (init.replyPort as SendPort).send({
    'type': 'ready',
    'port': port.sendPort,
    'interpreterInitMs': 1,
    'warmupMs': 1,
    'engine': 'gpu',
  });
  port.listen((dynamic message) {
    if (message == 'dispose') port.close();
  });
}

CameraImage frame() =>
    // ignore: deprecated_member_use
    CameraImage.fromPlatformData({
      'format': 17,
      'width': 4,
      'height': 2,
      'planes': [
        {'bytes': Uint8List(12), 'bytesPerRow': 4},
      ],
    });

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late Directory folder;
  late List<String> opened;
  late List<(String, Map<String, Object?>)> events;
  setUp(() {
    folder = Directory.systemTemp.createTempSync('yolo-engine');
    opened = [];
    events = [];
  });
  tearDown(() {
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(const MethodChannel('navigation/beta'), null);
    folder.deleteSync(recursive: true);
  });

  GpuRecordStore store([String key = 'build 21']) =>
      GpuRecordStore(directory: folder.path, key: key);
  Future<GpuRecord> saved() async => (await store().read())!;

  /// A launch of the app. [gpu] opens `fp16`, [gpu32] `fp32`.
  Future<AdaptiveYoloService> launch(
    void Function(dynamic) gpu, {
    void Function(dynamic)? gpu32,
    GpuRecordStore? records,
    Duration retryAge = const Duration(minutes: 1),
  }) async {
    Future<ByteData> model() async => ByteData(1);
    final service = AdaptiveYoloService(
      // A busy computer must not decide whether the CPU repeats a frame.
      maxRetryAge: retryAge,
      race: EngineRace(warmUpFrames: EngineRace.settleFrames),
      modelLoader: model,
      workerEntryPoint: cpuWorker,
      store: records ?? store(),
      gpuEngine: (mode) {
        opened.add(mode);
        return LocalYoloService(
          modelLoader: model,
          workerEntryPoint: mode == 'fp32' ? gpu32 ?? gpu : gpu,
          hungFrameThreshold: const Duration(milliseconds: 700),
        );
      },
    )..onEngine = (event, data) => events.add((event, data));
    addTearDown(service.dispose);
    await service.initialize();
    return service;
  }

  Future<List<String>> run(AdaptiveYoloService service, int frames) async => [
    for (var i = 0; i < frames; i++)
      (await service.detectNv21(frame(), 0)).engine,
  ];
  const round = EngineRace.sampleFrames + EngineRace.settleFrames;

  /// Android's record of the last crash.
  void crash(DateTime time, List<String> libraries) =>
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMethodCallHandler(
            const MethodChannel('navigation/beta'),
            (call) async => {
              'supported': true,
              'kind': 'native',
              'time_ms': time.millisecondsSinceEpoch,
              'libraries': libraries,
            },
          );

  test('detection runs on the CPU while nothing is known of the GPU', () async {
    final service = await launch(fastGpu);
    expect(await run(service, 3), everyElement('xnnpack'));
    expect(opened, isEmpty);
  });

  test('a faster GPU takes over and is used at once next time', () async {
    final service = await launch(fastGpu);
    await service.prepareGpu(idle: true);
    expect(opened, ['fp16']);
    final used = await run(service, 2 * round + 5);
    expect(used.take(round), everyElement('xnnpack'));
    expect(used.skip(round), everyElement('gpu'));
    expect(service.summary, startsWith('работает видеоядро'));
    final record = await saved();
    expect(record.verdicts, {'fp16': GpuVerdict.works});
    expect(record.opening, isNull);
    expect(record.gpuMs, lessThan(record.cpuMs!));
    expect(events.map((e) => e.$1), ['gpu_opened', 'engine']);

    // Known to be safe, so it may open during detection.
    final next = await launch(fastGpu);
    await next.prepareGpu(idle: false);
    expect(await run(next, 3), everyElement('gpu'));
  });

  test('the first opening ever waits until detection is off', () async {
    final service = await launch(fastGpu);
    await service.prepareGpu(idle: false);
    expect(opened, isEmpty);
    await service.prepareGpu(idle: true);
    expect(opened, ['fp16']);
  });

  test('a slow GPU is unloaded and not opened again', () async {
    final service = await launch(slowGpu);
    await service.prepareGpu(idle: true);
    final used = await run(service, 2 * round + 5);
    expect(used.where((e) => e == 'gpu'), hasLength(round));
    expect(used.last, 'xnnpack');
    expect((await saved()).verdicts, {'fp16': GpuVerdict.slow});
    expect(
      service.summary,
      allOf(
        startsWith('работает процессор'),
        endsWith('видеоядро не используется (медленнее процессора)'),
      ),
    );
    final next = await launch(slowGpu);
    await next.prepareGpu(idle: true);
    expect(opened, ['fp16']);
  });

  test('a GPU that computes 16 bits wrong gets a chance in 32 bits', () async {
    final service = await launch(wrongGpu, gpu32: fastGpu);
    await service.prepareGpu(idle: true);
    expect(opened, ['fp16', 'fp32']);
    expect((await saved()).verdicts, {
      'fp16': GpuVerdict.wrong,
      'fp32': GpuVerdict.works,
    });
    final next = await launch(wrongGpu, gpu32: fastGpu);
    await next.prepareGpu(idle: true);
    expect(opened, ['fp16', 'fp32', 'fp32']);
  });

  test('without a driver the CPU simply goes on', () async {
    final service = await launch(missingGpu);
    await service.prepareGpu(idle: true);
    expect(await run(service, round + 3), everyElement('xnnpack'));
    expect((await saved()).verdicts, {
      'fp16': GpuVerdict.unavailable,
      'fp32': GpuVerdict.unavailable,
    });
  });

  test('a GPU error loses no frame, and the second one is final', () async {
    final service = await launch(failingGpu);
    await service.prepareGpu(idle: true);
    final used = await run(service, round + 8);
    expect(used.where((e) => e == 'gpu'), hasLength(3));
    expect(used, hasLength(round + 8));
    expect(used.last, 'xnnpack');
    expect((await saved()).verdicts, {'fp16': GpuVerdict.works});
    // Not again in this run.
    await service.prepareGpu(idle: true);
    expect(opened, ['fp16']);

    final next = await launch(failingGpu);
    await next.prepareGpu(idle: true);
    await run(next, round + 8);
    expect((await saved()).verdicts, {'fp16': GpuVerdict.failed});
  });

  test('a stuck GPU costs one frame', () async {
    final service = await launch(
      stuckGpu,
      retryAge: const Duration(milliseconds: 500),
    );
    await service.prepareGpu(idle: true);
    await run(service, round);
    await expectLater(
      service.detectNv21(frame(), 0),
      throwsA(isA<YoloWorkerHung>()),
    );
    expect(service.isBusy, isFalse);
    expect(await run(service, 3), everyElement('xnnpack'));
  });

  test('stopping detection cancels the frame on either engine', () async {
    final service = await launch(fastGpu);
    await service.prepareGpu(idle: true);
    await run(service, round);
    final pending = service.detectNv21(frame(), 0);
    expect(service.isBusy, isTrue);
    service.cancelPending();
    await expectLater(pending, throwsA(isA<YoloRequestCancelled>()));
    while (service.isBusy) {
      await Future<void>.delayed(const Duration(milliseconds: 2));
    }
    expect(await run(service, 2), everyElement('gpu'));
  });

  group('a driver that takes the app down', () {
    /// What a launch leaves behind that died while opening the GPU.
    void died({int unfinished = 0}) => store().write(
      GpuRecord('build 21')
        ..opening = 'fp16'
        ..unfinished = unfinished
        ..usedAt = DateTime(2026, 12, 20, 12).millisecondsSinceEpoch,
    );

    test('the mark is on disk before the engine opens', () async {
      String? during;
      final service = AdaptiveYoloService(
        modelLoader: () async => ByteData(1),
        workerEntryPoint: cpuWorker,
        store: store(),
        gpuEngine: (mode) {
          during = File('${folder.path}/yolo-gpu.json').readAsStringSync();
          return LocalYoloService(
            modelLoader: () async => ByteData(1),
            workerEntryPoint: fastGpu,
          );
        },
      );
      addTearDown(service.dispose);
      await service.initialize();
      await service.prepareGpu(idle: true);
      expect(during, contains('"opening":"fp16"'));
    });

    test('is not opened again after a recorded crash', () async {
      died();
      crash(DateTime(2026, 12, 20, 12, 0, 5), ['libc.so']);
      final service = await launch(fastGpu);
      await service.prepareGpu(idle: true);
      expect(opened, ['fp32'], reason: 'only fp16 crashed');
      expect((await saved()).verdicts['fp16'], GpuVerdict.crashed);
    });

    test('an app closed by the user is tried again, but not forever', () async {
      died();
      crash(DateTime(2026, 12, 19), ['libc.so']); // an older crash
      final service = await launch(fastGpu);
      await service.prepareGpu(idle: true);
      expect(opened, ['fp16']);

      died(unfinished: 2);
      opened.clear();
      final later = await launch(fastGpu);
      await later.prepareGpu(idle: true);
      expect(opened, ['fp32']);
    });

    test('a later crash counts only with a graphics library in it', () async {
      GpuRecord working() => GpuRecord('build 21')
        ..verdicts['fp16'] = GpuVerdict.works
        ..usedAt = DateTime(2026, 12, 20, 12).millisecondsSinceEpoch;
      store().write(working());
      crash(DateTime(2026, 12, 20, 13), ['libvosk.so']);
      await (await launch(fastGpu)).prepareGpu(idle: true);
      expect(opened, ['fp16']);

      opened.clear();
      store().write(working());
      crash(DateTime(2026, 12, 20, 13), ['libc.so', 'libOpenCL_adreno.so']);
      await (await launch(fastGpu)).prepareGpu(idle: true);
      expect(opened, ['fp32']);
    });

    test('an update of the app or of Android starts afresh', () async {
      store().write(
        GpuRecord('build 21')..verdicts['fp16'] = GpuVerdict.crashed,
      );
      final service = await launch(fastGpu, records: store('build 22'));
      await service.prepareGpu(idle: true);
      expect(opened, ['fp16']);
    });

    test('a damaged record is no reason to fail', () async {
      File('${folder.path}/yolo-gpu.json').writeAsStringSync('{"key":');
      final service = await launch(fastGpu);
      await service.prepareGpu(idle: true);
      expect(opened, ['fp16']);
    });

    test('the driver is not touched when the mark cannot be written', () async {
      final service = await launch(
        fastGpu,
        records: GpuRecordStore(directory: '${folder.path}/missing', key: 'k'),
      );
      await service.prepareGpu(idle: true);
      expect(opened, isEmpty);
    });
  });

  test('without Android there is no GPU engine', () async {
    final service = await launch(fastGpu, records: GpuRecordStore());
    await service.prepareGpu(idle: true);
    expect(opened, isEmpty);
    expect(await run(service, 2), everyElement('xnnpack'));
  });
}
