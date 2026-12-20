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

/// Which pixels of a camera frame the model input reads, and where they go.
/// The input takes one source pixel per model pixel, so a 720x1280 frame
/// gives a 288x416 model 234x416 of its pixels; the rest is never looked at.
class YoloSampling {
  factory YoloSampling({
    required int width,
    required int height,
    required int rotation,
    required int inputWidth,
    required int inputHeight,
  }) {
    if (!isSupportedYoloSide(inputWidth) || !isSupportedYoloSide(inputHeight)) {
      throw ArgumentError(
        'Expected multiples of 32 in 160..1280, got ${inputWidth}x$inputHeight',
      );
    }
    if (width <= 0 || height <= 0) {
      throw const FormatException('Invalid frame dimensions');
    }
    if (rotation != 0 && rotation != 90 && rotation != 180 && rotation != 270) {
      throw ArgumentError.value(rotation, 'rotation', 'Expected 0/90/180/270');
    }
    final turned = rotation == 90 || rotation == 270;
    final uprightWidth = turned ? height : width;
    final uprightHeight = turned ? width : height;
    final scale = math.min(
      inputWidth / uprightWidth,
      inputHeight / uprightHeight,
    );
    final scaledWidth = (uprightWidth * scale)
        .round()
        .clamp(1, inputWidth)
        .toInt();
    final scaledHeight = (uprightHeight * scale)
        .round()
        .clamp(1, inputHeight)
        .toInt();

    // Pixel of the upright picture shown by each column and row of the model
    // input, then its place in the frame as the sensor delivers it.
    final across = Int32List(scaledWidth), down = Int32List(scaledHeight);
    for (var x = 0; x < scaledWidth; x++) {
      final at = ((2 * x + 1) * uprightWidth) ~/ (2 * scaledWidth);
      final upright = at < uprightWidth ? at : uprightWidth - 1;
      across[x] = rotation == 90 || rotation == 180
          ? uprightWidth - 1 - upright
          : upright;
    }
    for (var y = 0; y < scaledHeight; y++) {
      final at = ((2 * y + 1) * uprightHeight) ~/ (2 * scaledHeight);
      final upright = at < uprightHeight ? at : uprightHeight - 1;
      down[y] = rotation == 180 || rotation == 270
          ? uprightHeight - 1 - upright
          : upright;
    }
    return YoloSampling._(
      width: width,
      height: height,
      rotation: rotation,
      inputWidth: inputWidth,
      inputHeight: inputHeight,
      scale: scale,
      columns: turned ? down : across,
      rows: turned ? across : down,
    );
  }

  YoloSampling._({
    required this.width,
    required this.height,
    required this.rotation,
    required this.inputWidth,
    required this.inputHeight,
    required this.scale,
    required this.columns,
    required this.rows,
  });

  /// The frame as the sensor delivers it.
  final int width, height, rotation;
  final int inputWidth, inputHeight;
  final double scale;

  /// Columns and rows of the frame that are read, in the order in which the
  /// model input uses them.
  final Int32List columns, rows;

  /// The sensor's rows are columns of the upright picture.
  bool get turned => rotation == 90 || rotation == 270;
  int get scaledWidth => turned ? rows.length : columns.length;
  int get scaledHeight => turned ? columns.length : rows.length;

  /// Bytes of a sampled frame: luma, V and U of every sample.
  int get sampledBytes => 3 * columns.length * rows.length;

  bool matches(
    int width,
    int height,
    int rotation,
    int inputWidth,
    int inputHeight,
  ) =>
      this.width == width &&
      this.height == height &&
      this.rotation == rotation &&
      this.inputWidth == inputWidth &&
      this.inputHeight == inputHeight;
}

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
  final sampling = YoloSampling(
    width: width,
    height: height,
    rotation: rotation,
    inputWidth: inputWidth ?? side,
    inputHeight: inputHeight ?? side,
  );
  if (rowStride < width) {
    throw const FormatException('Invalid NV21 dimensions or stride');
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

  // Offsets of every sampled column and row, precomputed so that the pixel
  // loop has no rotation branch and no multiplications.
  return _fillYoloInput(
    pixels: nv21,
    sampling: sampling,
    nhwc: nhwc,
    outputBuffer: outputBuffer,
    columnLuma: sampling.columns,
    columnChroma: _offsets(sampling.columns, (x) => x & ~1),
    rowLuma: _offsets(sampling.rows, (y) => y * rowStride),
    rowChroma: _offsets(sampling.rows, (y) => uvStart + (y >> 1) * rowStride),
  );
}

/// The same input from a frame that holds only the pixels [sampling] reads
/// (the camera plugin's FrameSampling): their luma, row by row, then their V
/// and U, interleaved.
PreparedYoloInput prepareYoloInputFromSamples({
  required Uint8List samples,
  required YoloSampling sampling,
  bool nhwc = false,
  Float32List? outputBuffer,
}) {
  if (samples.length != sampling.sampledBytes) {
    throw FormatException(
      'Expected ${sampling.sampledBytes} bytes of samples, '
      'got ${samples.length}',
    );
  }
  final stride = sampling.columns.length;
  final chromaStart = stride * sampling.rows.length;
  final columns = Int32List(stride), rows = Int32List(sampling.rows.length);
  for (var i = 0; i < columns.length; i++) {
    columns[i] = i;
  }
  for (var i = 0; i < rows.length; i++) {
    rows[i] = i * stride;
  }
  return _fillYoloInput(
    pixels: samples,
    sampling: sampling,
    nhwc: nhwc,
    outputBuffer: outputBuffer,
    columnLuma: columns,
    columnChroma: _offsets(columns, (x) => 2 * x),
    rowLuma: rows,
    rowChroma: _offsets(rows, (y) => chromaStart + 2 * y),
  );
}

Int32List _offsets(Int32List from, int Function(int) offset) {
  final offsets = Int32List(from.length);
  for (var i = 0; i < from.length; i++) {
    offsets[i] = offset(from[i]);
  }
  return offsets;
}

/// Letterbox and colour conversion. The luma of a sample is at the sum of the
/// luma offsets of its column and row; V and U are at the sum of the others.
PreparedYoloInput _fillYoloInput({
  required Uint8List pixels,
  required YoloSampling sampling,
  required bool nhwc,
  required Float32List? outputBuffer,
  required Int32List columnLuma,
  required Int32List columnChroma,
  required Int32List rowLuma,
  required Int32List rowChroma,
}) {
  final outWidth = sampling.inputWidth, outHeight = sampling.inputHeight;
  final scaledWidth = sampling.scaledWidth;
  final scaledHeight = sampling.scaledHeight;
  final padLeft = (outWidth - scaledWidth) ~/ 2;
  final padTop = (outHeight - scaledHeight) ~/ 2;

  final planeSize = outWidth * outHeight;
  const inv255 = 1.0 / 255.0;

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

  // A quarter turn swaps the roles: the frame's rows run across the picture.
  final acrossLuma = sampling.turned ? rowLuma : columnLuma;
  final acrossChroma = sampling.turned ? rowChroma : columnChroma;
  final downLuma = sampling.turned ? columnLuma : rowLuma;
  final downChroma = sampling.turned ? columnChroma : rowChroma;
  final unit = _unitLut;

  for (var y = 0; y < scaledHeight; y++) {
    final lumaAt = downLuma[y], chromaAt = downChroma[y];
    final destRow = (y + padTop) * outWidth + padLeft;

    for (var x = 0; x < scaledWidth; x++) {
      final luma = pixels[lumaAt + acrossLuma[x]];
      final uvIndex = chromaAt + acrossChroma[x];
      final v = pixels[uvIndex] - 128;
      final u = pixels[uvIndex + 1] - 128;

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
    sourceWidth: sampling.turned ? sampling.height : sampling.width,
    sourceHeight: sampling.turned ? sampling.width : sampling.height,
    scale: sampling.scale,
    padLeft: padLeft,
    padTop: padTop,
    inputWidth: outWidth,
    inputHeight: outHeight,
  );
}
