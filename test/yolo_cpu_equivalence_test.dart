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

/// What the camera plugin returns for [sampling] (ImageProxyUtils.java has its
/// own test that it reads the same pixels).
Uint8List samplesOf(
  Uint8List nv21,
  int height,
  int stride,
  YoloSampling sampling,
) => Uint8List.fromList([
  for (final y in sampling.rows)
    for (final x in sampling.columns) nv21[y * stride + x],
  for (final y in sampling.rows)
    for (final x in sampling.columns)
      for (final vu in [0, 1])
        nv21[stride * height + (y >> 1) * stride + (x & ~1) + vu],
]);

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

  test('the detector\'s own pixels give the same tensor as the frame', () {
    final rng = math.Random(23);
    for (final (w, h, stride) in [
      (1280, 720, 1280),
      (1280, 720, 1344),
      (640, 480, 640),
      (720, 1280, 720),
    ]) {
      final nv21 = randomNv21(rng, w, h, stride);
      for (final rotation in [0, 90, 180, 270]) {
        for (final (inW, inH, nhwc) in [(288, 416, true), (320, 320, false)]) {
          final sampling = YoloSampling(
            width: w,
            height: h,
            rotation: rotation,
            inputWidth: inW,
            inputHeight: inH,
          );
          final a = prepareYoloInputFromNv21(
            nv21: nv21,
            width: w,
            height: h,
            rowStride: stride,
            rotation: rotation,
            nhwc: nhwc,
            inputWidth: inW,
            inputHeight: inH,
          );
          final b = prepareYoloInputFromSamples(
            samples: samplesOf(nv21, h, stride, sampling),
            sampling: sampling,
            nhwc: nhwc,
          );
          final reason = '$w x $h r$rotation input $inW x $inH';
          expect(b.bytes, orderedEquals(a.bytes), reason: reason);
          expect(
            [b.scale, b.padLeft, b.padTop, b.sourceWidth, b.sourceHeight],
            [a.scale, a.padLeft, a.padTop, a.sourceWidth, a.sourceHeight],
            reason: reason,
          );
        }
      }
    }
  });

  test('a camera frame shrinks to a fifth, and wrong sizes are refused', () {
    final sampling = YoloSampling(
      width: 1280,
      height: 720,
      rotation: 90,
      inputWidth: 288,
      inputHeight: 416,
    );
    expect([sampling.rows.length, sampling.columns.length], [234, 416]);
    expect(sampling.sampledBytes, 292032); // of 1382400
    expect(sampling.matches(1280, 720, 90, 288, 416), isTrue);
    expect(sampling.matches(1280, 720, 0, 288, 416), isFalse);
    expect(
      () => prepareYoloInputFromSamples(
        samples: Uint8List(1382400),
        sampling: sampling,
      ),
      throwsFormatException,
    );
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
