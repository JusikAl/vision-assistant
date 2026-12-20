import 'dart:io';
import 'dart:isolate';
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:navisense/services/local_yolo_service.dart';
import 'package:navisense/services/yolo_acceleration.dart';

/// Reports the model it was given, like the real worker after ready.
void modelEchoWorker(dynamic init) {
  final commands = ReceivePort();
  final reply = init.replyPort as SendPort;
  final bytes = (init.model as TransferableTypedData).materialize();
  reply.send({
    'type': 'ready',
    'port': commands.sendPort,
    'interpreterInitMs': 1,
    'warmupMs': 1,
    'engine': 'xnnpack-fp16',
    'pinnedCores': [4, 5, 6, 7],
    'nice': init.nice,
    'inputWidth': 256,
    'inputHeight': 416,
  });
  reply.send({
    'type': 'model_info',
    'bytes': bytes.lengthInBytes,
    'sha256': 'f' * 64,
  });
  commands.listen((dynamic message) {
    if (message == 'dispose') {
      reply.send({'type': 'disposed'});
      commands.close();
    }
  });
}

void main() {
  group('performanceCores', () {
    test('drops the efficiency cluster of a 4+4 phone', () {
      // CPH2727-like: cpu0-3 slowest (the voice bridge pins Vosk there).
      expect(
        performanceCores({
          0: 325,
          1: 325,
          2: 325,
          3: 325,
          4: 1024,
          5: 1024,
          6: 1024,
          7: 1024,
        }),
        [4, 5, 6, 7],
      );
    });

    test('keeps middle and prime clusters, sorted', () {
      expect(
        performanceCores({7: 1024, 0: 200, 5: 700, 1: 200, 6: 700, 4: 700}),
        [4, 5, 6, 7],
      );
    });

    test('nothing to pin when cores are equal or unknown', () {
      expect(performanceCores({0: 1024, 1: 1024}), isEmpty);
      expect(performanceCores({}), isEmpty);
    });
  });

  test('readCpuCapacities reads cpuN/cpu_capacity until the first gap', () {
    final root = Directory.systemTemp.createTempSync('cpu_capacity');
    addTearDown(() => root.deleteSync(recursive: true));
    for (final (cpu, value) in [(0, '325\n'), (1, '325'), (2, 'bad')]) {
      final dir = Directory('${root.path}/cpu$cpu')..createSync();
      File('${dir.path}/cpu_capacity').writeAsStringSync(value);
    }
    Directory('${root.path}/cpu3').createSync(); // no capacity file
    Directory('${root.path}/cpu5').createSync(); // after a gap: not read
    File('${root.path}/cpu5/cpu_capacity').writeAsStringSync('1024');
    expect(readCpuCapacities(root: root.path), {0: 325, 1: 325});
  });

  group('ThreadPriority', () {
    late int nice;
    late bool refuse;
    late ThreadPriority priority;
    setUp(() {
      nice = 0;
      refuse = false;
      priority = ThreadPriority((which, who) => nice, (which, who, value) {
        expect((which, who), (0, 0)); // the calling thread only
        if (refuse) return -1;
        nice = value;
        return 0;
      });
    });

    test('is raised for the work and put back', () {
      expect(priority.run(-4, () => nice), -4);
      expect(nice, 0);
    });

    test('is put back after an error', () {
      expect(
        () => priority.run(-4, () => throw StateError('x')),
        throwsStateError,
      );
      expect(nice, 0);
    });

    test('a refusal does not stop the work', () {
      refuse = true;
      expect(priority.run(-4, () => 7), 7);
      expect(nice, 0);
    });
  });

  test('engine names follow the flags', () {
    expect(yoloEngineName(xnnpack: true, fp16: false, gpu: ''), 'xnnpack');
    expect(yoloEngineName(xnnpack: true, fp16: true, gpu: ''), 'xnnpack-fp16');
    expect(yoloEngineName(xnnpack: false, fp16: true, gpu: ''), 'cpu');
    expect(yoloEngineName(xnnpack: true, fp16: true, gpu: 'fp16'), 'gpu-fp16');
    expect(xnnpackForceFp16Flag, 0x4);
  });

  test('production defaults without dart-defines', () {
    final service = LocalYoloService();
    expect(service.threads, 2);
    expect(service.useXnnpack, isTrue);
    expect(service.fp16, isFalse);
    expect(service.pinPerformanceCores, isTrue);
    expect(service.gpu, isEmpty);
    expect(service.modelFile, isEmpty);
    // Behind the raster thread (-5) and the wake word (-16).
    expect(service.nice, -4);
    expect(ThreadPriority.open(), Platform.isAndroid ? isNotNull : isNull);
    expect(ThreadAffinity.open(), Platform.isAndroid ? isNotNull : isNull);
  });

  test('an unknown GPU mode is rejected', () {
    expect(() => LocalYoloService(gpu: 'fast'), throwsArgumentError);
    expect(() => LocalYoloService(nice: -21), throwsArgumentError);
  });

  test('a model file replaces the asset and is reported', () async {
    final dir = Directory.systemTemp.createTempSync('yolo_model');
    addTearDown(() => dir.deleteSync(recursive: true));
    final file = File('${dir.path}/model.tflite')
      ..writeAsBytesSync(Uint8List(1234));
    final service = LocalYoloService(
      modelFile: file.path,
      workerEntryPoint: modelEchoWorker,
    );
    addTearDown(service.dispose);
    await service.initialize();
    expect(service.engine, 'xnnpack-fp16');
    expect(service.pinnedCores, [4, 5, 6, 7]);
    expect(service.activeNice, -4);
    expect((service.inputWidth, service.inputHeight), (256, 416));
    final deadline = DateTime.now().add(const Duration(seconds: 5));
    while (service.modelBytes == null && DateTime.now().isBefore(deadline)) {
      await Future<void>.delayed(const Duration(milliseconds: 10));
    }
    expect(service.modelBytes, 1234);
    expect(service.modelSha256, 'f' * 64);
  });

  test('a missing model file fails initialization', () async {
    final service = LocalYoloService(
      modelFile: '${Directory.systemTemp.path}/no_such_model.tflite',
      workerEntryPoint: modelEchoWorker,
    );
    addTearDown(service.dispose);
    await expectLater(
      service.initialize(),
      throwsA(isA<FileSystemException>()),
    );
    expect(service.isReady, isFalse);
  });
}
