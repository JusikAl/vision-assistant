import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:navisense/services/yolo_postprocessor.dart';
import 'package:navisense/services/yolo_preprocessor.dart';

/// A model with a 416 (or 480) input must preprocess and decode exactly like
/// the 320 one, only on a larger grid: 3549 candidates at 416.
void main() {
  final nv21 = Uint8List.fromList([
    10, 20, 30, 40, // Y row 0
    50, 60, 70, 80, // Y row 1
    128, 128, 128, 128, // neutral VU row
  ]);

  test('anchor counts of the YOLO head', () {
    expect(yoloAnchorCount(320), 2100);
    expect(yoloAnchorCount(416), 3549);
    expect(yoloAnchorCount(480), 4725);
    expect(isSupportedYoloSide(320), isTrue);
    expect(isSupportedYoloSide(416), isTrue);
    expect(isSupportedYoloSide(400), isFalse);
  });

  test('NV21 letterbox on a 416 input', () {
    final input = prepareYoloInputFromNv21(
      nv21: nv21,
      width: 4,
      height: 2,
      rowStride: 4,
      rotation: 0,
      side: 416,
    );
    expect(input.side, 416);
    expect(input.padTop, 104);
    expect(input.bytes.length, 3 * 416 * 416 * 4);
    final tensor = Float32List.view(input.bytes.buffer);
    expect(tensor[0], closeTo(114 / 255, 0.001));
    expect(tensor[104 * 416], closeTo(10 / 255, 0.005));
  });

  test('a reused buffer of the wrong size is refused', () {
    expect(
      () => prepareYoloInputFromNv21(
        nv21: nv21,
        width: 4,
        height: 2,
        rowStride: 4,
        rotation: 0,
        side: 416,
        outputBuffer: Float32List(3 * 320 * 320),
      ),
      throwsArgumentError,
    );
  });

  test('decoding a [1, 29, 3549] output scales boxes by 416', () {
    const side = 416;
    final candidates = yoloAnchorCount(side);
    final tensor = Float32List(YoloPostprocessor.channels * candidates);
    // One person (class 3) in the middle, normalized coordinates.
    const i = 1234;
    tensor[0 * candidates + i] = 0.5; // cx
    tensor[1 * candidates + i] = 0.5; // cy
    tensor[2 * candidates + i] = 0.25; // w
    tensor[3 * candidates + i] = 0.5; // h
    tensor[(4 + 3) * candidates + i] = 0.8;
    final geometry = PreparedYoloInput(
      bytes: Uint8List(0),
      sourceWidth: side,
      sourceHeight: side,
      scale: 1,
      padLeft: 0,
      padTop: 0,
      side: side,
    );
    final detections = YoloPostprocessor.decodeFromFloat32(tensor, [
      1,
      YoloPostprocessor.channels,
      candidates,
    ], geometry);
    expect(detections, hasLength(1));
    expect(detections.single['class_name'], 'Person');
    final box = detections.single['bbox'] as List;
    expect(box[0], closeTo(156, 1e-6));
    expect(box[1], closeTo(104, 1e-6));
    expect(box[2], closeTo(260, 1e-6));
    expect(box[3], closeTo(312, 1e-6));
  });

  test('a 320 output after a 416 one still decodes (scratch reuse)', () {
    final tensor = Float32List(YoloPostprocessor.channels * 2100);
    tensor[0 * 2100 + 7] = 0.5;
    tensor[1 * 2100 + 7] = 0.5;
    tensor[2 * 2100 + 7] = 0.1;
    tensor[3 * 2100 + 7] = 0.1;
    tensor[(4 + 2) * 2100 + 7] = 0.6;
    final geometry = PreparedYoloInput(
      bytes: Uint8List(0),
      sourceWidth: 320,
      sourceHeight: 320,
      scale: 1,
      padLeft: 0,
      padTop: 0,
    );
    final detections = YoloPostprocessor.decodeFromFloat32(tensor, [
      1,
      YoloPostprocessor.channels,
      2100,
    ], geometry);
    expect(detections.single['class_name'], 'Car');
    expect((detections.single['bbox'] as List)[0], closeTo(144, 1e-6));
  });
}
