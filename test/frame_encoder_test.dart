import 'dart:async';
import 'dart:isolate';
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:image/image.dart' as image;
import 'package:yolo_live_detection/services/frame_encoder.dart';

import 'local_yolo_lifecycle_test.dart' show fakeFrame;

void exitingEncoder(SendPort _) {}
void silentEncoder(SendPort _) {
  ReceivePort().listen((_) {});
}

void stalledEncoder(SendPort reply) {
  final port = ReceivePort();
  reply.send(port.sendPort);
  port.listen((_) {});
}

void crashingEncoder(SendPort reply) {
  final port = ReceivePort();
  reply.send(port.sendPort);
  port.listen((_) => throw StateError('encoding failed'));
}

void slowEncoder(SendPort reply) {
  final port = ReceivePort();
  reply.send(port.sendPort);
  port.listen((_) {
    Timer(const Duration(milliseconds: 50), () {
      reply.send([
        true,
        TransferableTypedData.fromList([
          Uint8List.fromList([1, 2, 3]),
        ]),
      ]);
    });
  });
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  test(
    'real worker preserves NV21 rotation, bounds and JPEG contents',
    () async {
      final encoder = FrameEncoder();
      addTearDown(encoder.dispose);
      await Future.wait([encoder.start(), encoder.start()]);
      for (var i = 0; i < 5; i++) {
        final jpeg = await encoder.encode(fakeFrame(), 90, maxDimension: 4);
        final decoded = image.decodeJpg(jpeg)!;
        expect((decoded.width, decoded.height), (2, 4));
        expect(jpeg.take(2), [255, 216]);
        expect(encoder.isBusy, isFalse);
      }
    },
  );
  test('encoder never queues a second frame', () async {
    final encoder = FrameEncoder(workerEntryPoint: slowEncoder);
    addTearDown(encoder.dispose);
    await encoder.start();
    final first = encoder.encode(fakeFrame(), 0);
    await expectLater(encoder.encode(fakeFrame(), 0), throwsStateError);
    expect(await first, [1, 2, 3]);
  });
  test(
    'dispose during spawn completes initialization and remains idempotent',
    () async {
      for (var i = 0; i < 5; i++) {
        final encoder = FrameEncoder(workerEntryPoint: silentEncoder);
        final checked = expectLater(encoder.start(), throwsStateError);
        encoder.dispose();
        encoder.dispose();
        await checked;
        expect(encoder.isBusy, isFalse);
        await expectLater(encoder.start(), throwsStateError);
      }
    },
  );
  test(
    'dispose during encoding rejects pending work and drops late reply',
    () async {
      final encoder = FrameEncoder(workerEntryPoint: slowEncoder);
      await encoder.start();
      final checked = expectLater(
        encoder.encode(fakeFrame(), 0),
        throwsStateError,
      );
      encoder.dispose();
      await checked;
      expect(encoder.isBusy, isFalse);
    },
  );
  for (final worker in [exitingEncoder, silentEncoder]) {
    test(
      'exiting or silent worker releases initialization and supports retry',
      () async {
        final encoder = FrameEncoder(
          workerEntryPoint: worker,
          startupTimeout: const Duration(milliseconds: 100),
        );
        addTearDown(encoder.dispose);
        await expectLater(
          encoder.start(),
          throwsA(anyOf(isA<StateError>(), isA<TimeoutException>())),
        );
        await expectLater(
          encoder.start(),
          throwsA(anyOf(isA<StateError>(), isA<TimeoutException>())),
        );
        expect(encoder.isBusy, isFalse);
      },
    );
  }
  for (final worker in [crashingEncoder, stalledEncoder]) {
    test(
      'worker crash or timeout releases frame and permits a fresh worker',
      () async {
        final encoder = FrameEncoder(
          workerEntryPoint: worker,
          encodeTimeout: const Duration(milliseconds: 100),
        );
        addTearDown(encoder.dispose);
        await encoder.start();
        await expectLater(
          encoder.encode(fakeFrame(), 0),
          throwsA(anyOf(isA<StateError>(), isA<TimeoutException>())),
        );
        expect(encoder.isBusy, isFalse);
        await encoder.start();
      },
    );
  }
}
