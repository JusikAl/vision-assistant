// The CPU optimisation of YOLO pre/postprocessing must not change a single
// value: input tensors are compared bit for bit and detections exactly
// against the frozen pre-optimisation copy in tool/bench/yolo_reference.dart.
import 'dart:math' as math;
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:navisense/services/yolo_postprocessor.dart';
import 'package:navisense/services/yolo_preprocessor.dart';

import '../tool/bench/yolo_reference.dart';

Uint8List randomNv21(math.Random rng, int width, int height, int stride) {
  final chromaRows = (height + 1) ~/ 2;
  final bytes = Uint8List(stride * height + stride * chromaRows);
  for (var i = 0; i < bytes.length; i++) {
    bytes[i] = rng.nextInt(256);
  }
  return bytes;
}

Float32List randomOutput(math.Random rng, {required bool pixels}) {
  const n = YoloPostprocessor.candidatesCount;
  final t = Float32List(YoloPostprocessor.channels * n);
  for (var i = 0; i < n; i++) {
    t[i] = rng.nextDouble() * (pixels ? 320 : 1);
    t[n + i] = rng.nextDouble() * (pixels ? 320 : 1);
    t[2 * n + i] = rng.nextDouble() * (pixels ? 120 : .4);
    t[3 * n + i] = rng.nextDouble() * (pixels ? 120 : .4);
    for (var c = 0; c < YoloPostprocessor.classCount; c++) {
      // Mostly background, a few objects, exact ties and invalid scores.
      final r = rng.nextDouble();
      t[(c + 4) * n + i] = r < .97
          ? r * .2
          : r < .985
          ? .25 + rng.nextInt(60) / 100
          : r < .99
          ? .5
          : r < .995
          ? double.nan
          : double.infinity;
    }
  }
  return t;
}

Float32List transpose(Float32List channelsFirst) {
  const n = YoloPostprocessor.candidatesCount;
  const ch = YoloPostprocessor.channels;
  final out = Float32List(channelsFirst.length);
  for (var c = 0; c < ch; c++) {
    for (var i = 0; i < n; i++) {
      out[i * ch + c] = channelsFirst[c * n + i];
    }
  }
  return out;
}

void main() {
  test('NV21 preprocessing is bit-identical for all rotations and layouts', () {
    final rng = math.Random(11);
    for (final (w, h, stride) in [
      (640, 480, 640),
      (1280, 720, 1280),
      (641, 481, 704),
      (320, 240, 384),
    ]) {
      final nv21 = randomNv21(rng, w, h, stride);
      for (final rotation in [0, 90, 180, 270]) {
        for (final nhwc in [false, true]) {
          final a = referencePrepareNv21(
            nv21: nv21,
            width: w,
            height: h,
            rowStride: stride,
            rotation: rotation,
            nhwc: nhwc,
          );
          final b = prepareYoloInputFromNv21(
            nv21: nv21,
            width: w,
            height: h,
            rowStride: stride,
            rotation: rotation,
            nhwc: nhwc,
          );
          expect(
            b.bytes,
            orderedEquals(a.bytes),
            reason: '$w x $h r$rotation nhwc=$nhwc',
          );
          expect(
            [b.scale, b.padLeft, b.padTop, b.sourceWidth, b.sourceHeight],
            [a.scale, a.padLeft, a.padTop, a.sourceWidth, a.sourceHeight],
          );
        }
      }
    }
  });

  test('reused output buffer gives the same tensor as a fresh one', () {
    final rng = math.Random(3);
    final nv21 = randomNv21(rng, 640, 480, 640);
    final buffer = Float32List(3 * 320 * 320)..fillRange(0, 3 * 320 * 320, 7);
    final fresh = prepareYoloInputFromNv21(
      nv21: nv21,
      width: 640,
      height: 480,
      rowStride: 640,
      rotation: 90,
      nhwc: true,
    );
    final reused = prepareYoloInputFromNv21(
      nv21: nv21,
      width: 640,
      height: 480,
      rowStride: 640,
      rotation: 90,
      nhwc: true,
      outputBuffer: buffer,
    );
    expect(reused.bytes, orderedEquals(fresh.bytes));
  });

  test('postprocessing returns exactly the same detections', () {
    final rng = math.Random(5);
    final geometry = PreparedYoloInput(
      bytes: Uint8List(0),
      sourceWidth: 480,
      sourceHeight: 640,
      scale: .5,
      padLeft: 40,
      padTop: 0,
    );
    for (var round = 0; round < 20; round++) {
      final first = randomOutput(rng, pixels: round.isEven);
      for (final (tensor, shape) in [
        (
          first,
          const [
            1,
            YoloPostprocessor.channels,
            YoloPostprocessor.candidatesCount,
          ],
        ),
        (
          transpose(first),
          const [
            1,
            YoloPostprocessor.candidatesCount,
            YoloPostprocessor.channels,
          ],
        ),
      ]) {
        final expected = ReferencePostprocessor.decodeFromFloat32(
          tensor,
          shape,
          geometry,
        );
        final actual = YoloPostprocessor.decodeFromFloat32(
          tensor,
          shape,
          geometry,
        );
        expect(actual, expected, reason: 'round $round shape $shape');
      }
    }
  });

  test('class names and order are unchanged', () {
    expect(YoloPostprocessor.classNames, ReferencePostprocessor.classNames);
  });
}
