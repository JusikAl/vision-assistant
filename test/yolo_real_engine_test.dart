@TestOn('vm')
library;

// The real model and the real LiteRT library behind the app's own worker, on
// a computer. Skipped without the library; run it with
//   $env:TFLITE_C_LIBRARY = "$PWD/.venv/Lib/site-packages/ai_edge_litert/libLiteRt.dll"
//   flutter test test/yolo_real_engine_test.dart
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:camera/camera.dart';
import 'package:camera_android_camerax/camera_android_camerax.dart'
    show sampledFrameFormat;
import 'package:flutter_test/flutter_test.dart';
import 'package:image/image.dart' as img;
import 'package:navisense/services/adaptive_yolo_service.dart';
import 'package:navisense/services/local_yolo_service.dart';
import 'package:navisense/services/yolo_preprocessor.dart' show YoloSampling;
import 'package:navisense/services/yolo_self_check.dart';

ByteData read(String path) =>
    ByteData.sublistView(File(path).readAsBytesSync());

/// A check picture as a camera frame: grey NV21, rows without padding.
CameraImage frameOf(int seed) {
  const width = 288, height = 416;
  final rgb = yoloCheckInput(
    width: width,
    height: height,
    nhwc: true,
    seed: seed,
  );
  final nv21 = Uint8List(width * height * 3 ~/ 2)
    ..fillRange(width * height, width * height * 3 ~/ 2, 128);
  for (var i = 0; i < width * height; i++) {
    nv21[i] =
        ((rgb[i * 3] * .299 + rgb[i * 3 + 1] * .587 + rgb[i * 3 + 2] * .114) *
                255)
            .round();
  }
  // ignore: deprecated_member_use
  return CameraImage.fromPlatformData({
    'format': 17,
    'width': width,
    'height': height,
    'planes': [
      {'bytes': nv21, 'bytesPerRow': width},
    ],
  });
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  final skip = Platform.environment['TFLITE_C_LIBRARY'] == null
      ? 'TFLITE_C_LIBRARY is not set'
      : null;

  LocalYoloService engine(String model, {ByteData Function()? check}) {
    final service = LocalYoloService(
      modelLoader: () async => read(model),
      expectedCheck: check == null ? null : () async => check(),
    );
    addTearDown(service.dispose);
    return service;
  }

  test('the float model passes its own check and then detects', () async {
    final service = engine(
      AdaptiveYoloService.gpuModelAsset,
      check: () => read(AdaptiveYoloService.gpuCheckAsset),
    );
    await service.initialize();
    expect((service.inputWidth, service.inputHeight), (288, 416));
    final result = await service.detectNv21(frameOf(yoloCheckSeeds.first), 0);
    expect((result.imageWidth, result.imageHeight), (288, 416));
    expect(result.engine, 'cpu');
  }, skip: skip);

  test('an answer that differs in one place is refused', () async {
    for (final at in [0, 1, 2]) {
      final service = engine(
        AdaptiveYoloService.gpuModelAsset,
        check: () {
          final data = read(AdaptiveYoloService.gpuCheckAsset);
          // One class value of one picture, moved by 0.05.
          final i = at * 29 * 2457 + 10 * 2457 + 1200;
          data.setInt16(
            i * 2,
            data.getInt16(i * 2, Endian.little) + yoloCheckScale ~/ 20,
            Endian.little,
          );
          return data;
        },
      );
      await expectLater(
        service.initialize(),
        throwsA(isA<YoloSelfCheckFailed>()),
      );
    }
  }, skip: skip);

  test('the INT8 model is another network for the check', () async {
    final service = engine(
      LocalYoloService.modelAssetPath,
      check: () => read(AdaptiveYoloService.gpuCheckAsset),
    );
    await expectLater(
      service.initialize(),
      throwsA(isA<YoloSelfCheckFailed>()),
    );
  }, skip: skip);

  test(
    'whole frames and the pixels the input reads: the same answer',
    () async {
      final service = engine(LocalYoloService.modelAssetPath);
      await service.initialize();
      const width = 1280, height = 720;
      final sampling = YoloSampling(
        width: width,
        height: height,
        rotation: 90,
        inputWidth: service.inputWidth,
        inputHeight: service.inputHeight,
      );
      var found = 0;
      for (final name in ['img01', 'img05', 'img09']) {
        final photo = img.decodeJpg(
          File('experiments/vlm_hallucination/test/annotation/images/$name.jpg')
              .readAsBytesSync(),
        )!;
        // The photo over a 720x1280 picture, turned as the sensor delivers it:
        // luma, then V and U of every second pixel.
        img.Pixel at(int sx, int sy) => photo.getPixel(
          (height - 1 - sy) * photo.width ~/ height,
          sx * photo.height ~/ width,
        );
        int byte(num value) => value.round().clamp(0, 255);
        final nv21 = Uint8List(width * height * 3 ~/ 2);
        for (var y = 0; y < height; y++) {
          for (var x = 0; x < width; x++) {
            final p = at(x, y), vu = width * height + (y >> 1) * width + x;
            nv21[y * width + x] = byte(p.r * .299 + p.g * .587 + p.b * .114);
            if (x.isEven && y.isEven) {
              nv21[vu] = byte(p.r * .5 - p.g * .419 - p.b * .081 + 128);
              nv21[vu + 1] = byte(p.b * .5 - p.r * .169 - p.g * .331 + 128);
            }
          }
        }
        final samples = Uint8List.fromList([
          for (final y in sampling.rows)
            for (final x in sampling.columns) nv21[y * width + x],
          for (final y in sampling.rows)
            for (final x in sampling.columns)
              for (final i in [0, 1])
                nv21[width * height + (y >> 1) * width + (x & ~1) + i],
        ]);
        CameraImage frame(int format, Uint8List bytes, int stride) =>
            // ignore: deprecated_member_use
            CameraImage.fromPlatformData({
              'format': format,
              'width': width,
              'height': height,
              'planes': [
                {'bytes': bytes, 'bytesPerRow': stride},
              ],
            });
        final a = await service.detectNv21(frame(17, nv21, width), 90);
        final b = await service.detectNv21(
          frame(sampledFrameFormat, samples, sampling.columns.length),
          90,
        );
        expect((b.imageWidth, b.imageHeight), (height, width));
        expect(jsonEncode(b.detections), jsonEncode(a.detections));
        found += a.detections.length;
      }
      printOnFailure('$found objects');
      expect(found, greaterThan(2));
    },
    skip: skip,
  );

  test('both models see the same objects', () async {
    final cpu = engine(LocalYoloService.modelAssetPath);
    final gpu = engine(AdaptiveYoloService.gpuModelAsset);
    await Future.wait([cpu.initialize(), gpu.initialize()]);
    for (final seed in yoloCheckSeeds) {
      final frame = frameOf(seed);
      final a = await cpu.detectNv21(frame, 0),
          b = await gpu.detectNv21(frame, 0);
      Set<Object?> certain(LocalYoloResult result) => {
        for (final d in result.detections)
          if ((d['confidence'] as num) > 0.4) d['class_name'],
      };
      final first = certain(a), second = certain(b);
      printOnFailure('seed $seed: $first, $second');
      expect(
        first.difference(second).length + second.difference(first).length,
        lessThanOrEqualTo(1),
      );
    }
  }, skip: skip);
}
