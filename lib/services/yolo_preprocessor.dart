import 'dart:math' as math;
import 'dart:typed_data';

import 'package:image/image.dart' as img;

/// Square model input side the app was built around. The worker reads the
/// actual input from the model's tensor: square (320, 416, 480, ...) or
/// rectangular, such as 256 wide x 416 high for the portrait camera frame.
const int kYoloDefaultInputSide = 320;

/// Candidate boxes of a YOLO head with strides 8, 16 and 32 on a square
/// input: 2100 at 320, 3549 at 416, 4725 at 480.
int yoloAnchorCount(int side) => yoloAnchorCountFor(side, side);

/// Candidate boxes on a [width] x [height] input: 2184 at 256 x 416.
int yoloAnchorCountFor(int width, int height) {
  var count = 0;
  for (final stride in const [8, 16, 32]) {
    count += (width ~/ stride) * (height ~/ stride);
  }
  return count;
}

/// A side the preprocessor and decoder accept: a multiple of 32 in 160..1280.
/// Width and height are checked separately.
bool isSupportedYoloSide(int side) =>
    side >= 160 && side <= 1280 && side % 32 == 0;

class PreparedYoloInput {
  const PreparedYoloInput({
    required this.bytes,
    required this.sourceWidth,
    required this.sourceHeight,
    required this.scale,
    required this.padLeft,
    required this.padTop,
    int side = kYoloDefaultInputSide,
    int? inputWidth,
    int? inputHeight,
  }) : inputWidth = inputWidth ?? side,
       inputHeight = inputHeight ?? side;

  final Uint8List bytes;
  final int sourceWidth;
  final int sourceHeight;
  final double scale;
  final int padLeft;
  final int padTop;

  /// Model input in pixels; the decoder scales normalized boxes by them
  /// (x by the width, y by the height).
  final int inputWidth, inputHeight;

  /// The side of a square input; the longer side of a rectangular one.
  int get side => math.max(inputWidth, inputHeight);
}

/// JPEG path retained for compatibility (not used offline). Always NCHW.
PreparedYoloInput prepareYoloInput(
  Uint8List jpegBytes, {
  int side = kYoloDefaultInputSide,
}) {
  final decoded = img.decodeImage(jpegBytes);
  if (decoded == null) {
    throw const FormatException('Cannot decode camera JPEG');
  }
  if (!isSupportedYoloSide(side)) {
    throw ArgumentError.value(side, 'side', 'Expected a multiple of 32');
  }

  final width = decoded.width;
  final height = decoded.height;
  if (width <= 0 || height <= 0) {
    throw const FormatException('Invalid JPEG dimensions');
  }

  final scale = math.min(side / width, side / height);
  final scaledWidth = (width * scale).round().clamp(1, side).toInt();
  final scaledHeight = (height * scale).round().clamp(1, side).toInt();
  final padLeft = (side - scaledWidth) ~/ 2;
  final padTop = (side - scaledHeight) ~/ 2;

  final resized = img.copyResize(
    decoded,
    width: scaledWidth,
    height: scaledHeight,
    interpolation: img.Interpolation.linear,
  );

  final values = Float32List(3 * side * side);
  values.fillRange(0, values.length, 114.0 / 255.0);

  final channelLength = side * side;

  for (var y = 0; y < scaledHeight; y++) {
    for (var x = 0; x < scaledWidth; x++) {
      final pixel = resized.getPixel(x, y);
      final index = (y + padTop) * side + x + padLeft;
      values[index] = pixel.r.toDouble() / 255.0;
      values[channelLength + index] = pixel.g.toDouble() / 255.0;
      values[channelLength * 2 + index] = pixel.b.toDouble() / 255.0;
    }
  }

  return PreparedYoloInput(
    bytes: values.buffer.asUint8List(
      values.offsetInBytes,
      values.lengthInBytes,
    ),
    sourceWidth: width,
    sourceHeight: height,
    scale: scale,
    padLeft: padLeft,
    padTop: padTop,
    side: side,
  );
}

// Integer RGB before clamping lies in [-227, 481] (BT.601 with |u|,|v| <=
// 128); the table covers [-256, 511] and stores clamp(c, 0, 255) / 255.
const int _lutOffset = 256;
final Float32List _unitLut = () {
  const inv255 = 1.0 / 255.0;
  final table = Float32List(768);
  for (var i = 0; i < table.length; i++) {
    final c = i - _lutOffset;
    table[i] = c <= 0 ? 0.0 : (c >= 255 ? 1.0 : c * inv255);
  }
  return table;
}();

/// Fast NV21 -> float32. Integer YUV->RGB, integer sampling.
///
/// [nhwc] = false -> planar NCHW  [1, 3, side, side]
/// [nhwc] = true  -> interleaved NHWC [1, side, side, 3]
/// (большинство TFLite-экспортов Ultralytics / onnx2tf — NHWC).
PreparedYoloInput prepareYoloInputFromNv21({
  required Uint8List nv21,
  required int width,
  required int height,
  required int rowStride,
  required int rotation,
  bool nhwc = false,
  Float32List? outputBuffer,
  int side = kYoloDefaultInputSide,
  int? inputWidth,
  int? inputHeight,
}) {
  final outWidth = inputWidth ?? side, outHeight = inputHeight ?? side;
  if (!isSupportedYoloSide(outWidth) || !isSupportedYoloSide(outHeight)) {
    throw ArgumentError(
      'Expected multiples of 32 in 160..1280, got ${outWidth}x$outHeight',
    );
  }
  if (width <= 0 || height <= 0 || rowStride < width) {
    throw const FormatException('Invalid NV21 dimensions or stride');
  }
  if (rotation != 0 && rotation != 90 && rotation != 180 && rotation != 270) {
    throw ArgumentError.value(rotation, 'rotation', 'Expected 0/90/180/270');
  }

  final uvRowBytes = ((width + 1) ~/ 2) * 2;
  if (uvRowBytes > rowStride) {
    throw const FormatException('NV21 stride too short for chroma');
  }

  final uvStart = rowStride * height;
  final chromaRows = (height + 1) ~/ 2;
  final requiredLength = uvStart + rowStride * (chromaRows - 1) + uvRowBytes;
  if (nv21.length < requiredLength) {
    throw FormatException(
      'NV21 buffer too small (${nv21.length} < $requiredLength)',
    );
  }

  final planeSize = outWidth * outHeight;
  const inv255 = 1.0 / 255.0;

  final swapAxes = rotation == 90 || rotation == 270;
  final orientedWidth = swapAxes ? height : width;
  final orientedHeight = swapAxes ? width : height;

  final scale = math.min(outWidth / orientedWidth, outHeight / orientedHeight);
  final scaledWidth = (orientedWidth * scale)
      .round()
      .clamp(1, outWidth)
      .toInt();
  final scaledHeight = (orientedHeight * scale)
      .round()
      .clamp(1, outHeight)
      .toInt();
  final padLeft = (outWidth - scaledWidth) ~/ 2;
  final padTop = (outHeight - scaledHeight) ~/ 2;

  if (outputBuffer != null && outputBuffer.length != 3 * planeSize) {
    throw ArgumentError(
      'Expected a 3x${outHeight}x$outWidth Float32 output buffer',
    );
  }
  final values = outputBuffer ?? Float32List(3 * planeSize);
  // Only letterbox pixels need clearing; image pixels are overwritten.
  final channels = nhwc ? 1 : 3;
  final pixelStride = nhwc ? 3 : 1;
  for (var channel = 0; channel < channels; channel++) {
    final base = channel * planeSize;
    values.fillRange(
      base,
      base + padTop * outWidth * pixelStride,
      114.0 * inv255,
    );
    values.fillRange(
      base + (padTop + scaledHeight) * outWidth * pixelStride,
      base + planeSize * pixelStride,
      114.0 * inv255,
    );
    if (padLeft > 0 || padLeft + scaledWidth < outWidth) {
      for (var y = padTop; y < padTop + scaledHeight; y++) {
        final row = base + y * outWidth * pixelStride;
        values.fillRange(row, row + padLeft * pixelStride, 114.0 * inv255);
        values.fillRange(
          row + (padLeft + scaledWidth) * pixelStride,
          row + outWidth * pixelStride,
          114.0 * inv255,
        );
      }
    }
  }

  // The rotation makes the source coordinate depend on the output column
  // through one axis and on the output row through the other. Both parts of
  // the luma and chroma offsets are precomputed once per column / per row,
  // so the per-pixel loop has no rotation branch and no multiplications.
  final colLuma = Int32List(scaledWidth), colChroma = Int32List(scaledWidth);
  for (var x = 0; x < scaledWidth; x++) {
    final mapped = ((2 * x + 1) * orientedWidth) ~/ (2 * scaledWidth);
    final orientedX = mapped < orientedWidth ? mapped : orientedWidth - 1;
    switch (rotation) {
      case 90: // sy = height - 1 - orientedX
        final sy = height - 1 - orientedX;
        colLuma[x] = sy * rowStride;
        colChroma[x] = (sy >> 1) * rowStride;
      case 180: // sx = width - 1 - orientedX
        final sx = width - 1 - orientedX;
        colLuma[x] = sx;
        colChroma[x] = sx & ~1;
      case 270: // sy = orientedX
        colLuma[x] = orientedX * rowStride;
        colChroma[x] = (orientedX >> 1) * rowStride;
      default: // sx = orientedX
        colLuma[x] = orientedX;
        colChroma[x] = orientedX & ~1;
    }
  }
  final unit = _unitLut;

  for (var y = 0; y < scaledHeight; y++) {
    final mappedY = ((2 * y + 1) * orientedHeight) ~/ (2 * scaledHeight);
    final orientedY = mappedY < orientedHeight ? mappedY : orientedHeight - 1;
    final int rowLuma, rowChroma;
    switch (rotation) {
      case 90: // sx = orientedY
        rowLuma = orientedY;
        rowChroma = uvStart + (orientedY & ~1);
      case 180: // sy = height - 1 - orientedY
        final sy = height - 1 - orientedY;
        rowLuma = sy * rowStride;
        rowChroma = uvStart + (sy >> 1) * rowStride;
      case 270: // sx = width - 1 - orientedY
        final sx = width - 1 - orientedY;
        rowLuma = sx;
        rowChroma = uvStart + (sx & ~1);
      default: // sy = orientedY
        rowLuma = orientedY * rowStride;
        rowChroma = uvStart + (orientedY >> 1) * rowStride;
    }

    final destRow = (y + padTop) * outWidth + padLeft;

    for (var x = 0; x < scaledWidth; x++) {
      final luma = nv21[rowLuma + colLuma[x]];
      final uvIndex = rowChroma + colChroma[x];
      final v = nv21[uvIndex] - 128;
      final u = nv21[uvIndex + 1] - 128;

      // Integer YUV->RGB (BT.601), scaled by 256. The table maps the clamped
      // value to value / 255 exactly as the previous per-pixel arithmetic.
      final rf = unit[luma + ((359 * v) >> 8) + _lutOffset];
      final gf = unit[luma - ((88 * u) >> 8) - ((183 * v) >> 8) + _lutOffset];
      final bf = unit[luma + ((454 * u) >> 8) + _lutOffset];

      final pixelIndex = destRow + x;

      if (nhwc) {
        final o = pixelIndex * 3;
        values[o] = rf;
        values[o + 1] = gf;
        values[o + 2] = bf;
      } else {
        values[pixelIndex] = rf;
        values[planeSize + pixelIndex] = gf;
        values[2 * planeSize + pixelIndex] = bf;
      }
    }
  }

  return PreparedYoloInput(
    bytes: values.buffer.asUint8List(
      values.offsetInBytes,
      values.lengthInBytes,
    ),
    sourceWidth: orientedWidth,
    sourceHeight: orientedHeight,
    scale: scale,
    padLeft: padLeft,
    padTop: padTop,
    inputWidth: outWidth,
    inputHeight: outHeight,
  );
}
