import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:navisense/services/yolo_postprocessor.dart';
import 'package:navisense/services/yolo_preprocessor.dart';

/// A 256 wide x 416 high model sees the portrait camera frame at the same
/// scale as the 416 x 416 one, with 11 px of padding instead of 91.
void main() {
  // A 1280x720 sensor frame, rotated 90° to the 720x1280 portrait frame.
  const sensorWidth = 1280, sensorHeight = 720;
  final nv21 = Uint8List(sensorWidth * sensorHeight * 3 ~/ 2);
  for (var y = 0; y < sensorHeight; y++) {
    for (var x = 0; x < sensorWidth; x++) {
      nv21[y * sensorWidth + x] = (x * 7 + y * 13) % 251;
    }
  }
  for (var i = sensorWidth * sensorHeight; i < nv21.length; i++) {
    nv21[i] = 96 + i % 64;
  }

  PreparedYoloInput prepare({int? width, int? height, bool nhwc = false}) =>
      prepareYoloInputFromNv21(
        nv21: nv21,
        width: sensorWidth,
        height: sensorHeight,
        rowStride: sensorWidth,
        rotation: 90,
        nhwc: nhwc,
        side: 416,
        inputWidth: width,
        inputHeight: height,
      );

  test('anchor count of a 256 x 416 head', () {
    expect(yoloAnchorCountFor(256, 416), 32 * 52 + 16 * 26 + 8 * 13);
    expect(yoloAnchorCountFor(256, 416), 2184);
    expect(yoloAnchorCountFor(416, 416), yoloAnchorCount(416));
  });

  for (final nhwc in [false, true]) {
    test('the same pixels as the square input, shifted (nhwc=$nhwc)', () {
      final square = prepare(nhwc: nhwc);
      final rect = prepare(width: 256, height: 416, nhwc: nhwc);
      expect(square.scale, rect.scale);
      expect((square.padLeft, square.padTop), (91, 0));
      expect((rect.padLeft, rect.padTop), (11, 0));
      expect((rect.inputWidth, rect.inputHeight), (256, 416));
      expect((rect.sourceWidth, rect.sourceHeight), (720, 1280));
      expect(rect.bytes.length, 3 * 256 * 416 * 4);

      final gray = Float32List.fromList([114 / 255])[0];
      final a = Float32List.view(square.bytes.buffer);
      final b = Float32List.view(rect.bytes.buffer);
      double at(Float32List t, int width, int c, int x, int y) => nhwc
          ? t[(y * width + x) * 3 + c]
          : t[c * width * 416 + y * width + x];
      for (var c = 0; c < 3; c++) {
        for (var y = 0; y < 416; y += 5) {
          for (var x = 0; x < 256; x++) {
            final inImage = x >= 11 && x < 11 + 234;
            final expected = inImage ? at(a, 416, c, x + 80, y) : gray;
            expect(at(b, 256, c, x, y), expected, reason: 'c=$c x=$x y=$y');
          }
        }
      }
    });
  }

  test('a reused buffer of the square size is refused', () {
    expect(
      () => prepareYoloInputFromNv21(
        nv21: nv21,
        width: sensorWidth,
        height: sensorHeight,
        rowStride: sensorWidth,
        rotation: 90,
        inputWidth: 256,
        inputHeight: 416,
        outputBuffer: Float32List(3 * 416 * 416),
      ),
      throwsArgumentError,
    );
    expect(
      () => prepare(width: 250, height: 416),
      throwsArgumentError,
      reason: 'not a multiple of 32',
    );
  });

  test('normalized boxes scale x by the width and y by the height', () {
    final geometry = prepare(width: 256, height: 416);
    final candidates = yoloAnchorCountFor(256, 416);
    final tensor = Float32List(YoloPostprocessor.channels * candidates);
    const index = 1000, personChannel = 4 + 3;
    // Centre (0.5, 0.25) of the input, 0.25 of its width, 0.1 of its height.
    tensor[0 * candidates + index] = 0.5;
    tensor[1 * candidates + index] = 0.25;
    tensor[2 * candidates + index] = 0.25;
    tensor[3 * candidates + index] = 0.1;
    tensor[personChannel * candidates + index] = 0.9;

    final detections = YoloPostprocessor.decodeFromFloat32(tensor, [
      1,
      YoloPostprocessor.channels,
      candidates,
    ], geometry);
    expect(detections, hasLength(1));
    expect(detections.single['class_name'], 'Person');
    final box = (detections.single['bbox'] as List).cast<double>();
    // Input pixels: x 96..160, y 83.2..124.8; minus padLeft 11, / 0.325.
    const scale = 0.325;
    expect(box[0], closeTo((96 - 11) / scale, 1e-6));
    expect(box[2], closeTo((160 - 11) / scale, 1e-6));
    expect(box[1], closeTo(83.2 / scale, 1e-6));
    expect(box[3], closeTo(124.8 / scale, 1e-6));
  });
}
