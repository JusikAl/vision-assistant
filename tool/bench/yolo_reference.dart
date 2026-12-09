// FROZEN COPY of the YOLO pre/postprocessing before the CPU optimisation
// (yolo_preprocessor.dart / yolo_postprocessor.dart at git HEAD). Used only
// by tool/bench/yolo_cpu_bench.dart and test/yolo_cpu_equivalence_test.dart
// to prove that the optimised code returns bit-identical tensors/detections.
// ignore_for_file: prefer_final_locals
import 'dart:math' as math;
import 'dart:typed_data';

import 'package:navisense/services/yolo_preprocessor.dart'
    show PreparedYoloInput;

/// Fast NV21 -> float32. Integer YUV->RGB, integer sampling.
///
/// [nhwc] = false -> planar NCHW  [1, 3, 320, 320]
/// [nhwc] = true  -> interleaved NHWC [1, 320, 320, 3]
/// (большинство TFLite-экспортов Ultralytics / onnx2tf — NHWC).
PreparedYoloInput referencePrepareNv21({
  required Uint8List nv21,
  required int width,
  required int height,
  required int rowStride,
  required int rotation,
  bool nhwc = false,
  Float32List? outputBuffer,
}) {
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

  const side = 320;
  const planeSize = side * side;
  const inv255 = 1.0 / 255.0;

  final swapAxes = rotation == 90 || rotation == 270;
  final orientedWidth = swapAxes ? height : width;
  final orientedHeight = swapAxes ? width : height;

  final scale = math.min(side / orientedWidth, side / orientedHeight);
  final scaledWidth = (orientedWidth * scale).round().clamp(1, side).toInt();
  final scaledHeight = (orientedHeight * scale).round().clamp(1, side).toInt();
  final padLeft = (side - scaledWidth) ~/ 2;
  final padTop = (side - scaledHeight) ~/ 2;

  if (outputBuffer != null && outputBuffer.length != 3 * planeSize) {
    throw ArgumentError('Expected a 3x320x320 Float32 output buffer');
  }
  final values = outputBuffer ?? Float32List(3 * planeSize);
  // Only letterbox pixels need clearing; image pixels are overwritten.
  final channels = nhwc ? 1 : 3;
  final pixelStride = nhwc ? 3 : 1;
  for (var channel = 0; channel < channels; channel++) {
    final base = channel * planeSize;
    values.fillRange(base, base + padTop * side * pixelStride, 114.0 * inv255);
    values.fillRange(
      base + (padTop + scaledHeight) * side * pixelStride,
      base + planeSize * pixelStride,
      114.0 * inv255,
    );
    if (padLeft > 0 || padLeft + scaledWidth < side) {
      for (var y = padTop; y < padTop + scaledHeight; y++) {
        final row = base + y * side * pixelStride;
        values.fillRange(row, row + padLeft * pixelStride, 114.0 * inv255);
        values.fillRange(
          row + (padLeft + scaledWidth) * pixelStride,
          row + side * pixelStride,
          114.0 * inv255,
        );
      }
    }
  }

  final xMap = Int32List(scaledWidth);
  for (var x = 0; x < scaledWidth; x++) {
    final mapped = ((2 * x + 1) * orientedWidth) ~/ (2 * scaledWidth);
    xMap[x] = mapped < orientedWidth ? mapped : orientedWidth - 1;
  }

  for (var y = 0; y < scaledHeight; y++) {
    final mappedY = ((2 * y + 1) * orientedHeight) ~/ (2 * scaledHeight);
    final orientedY = mappedY < orientedHeight ? mappedY : orientedHeight - 1;

    final destRow = (y + padTop) * side + padLeft;

    for (var x = 0; x < scaledWidth; x++) {
      final orientedX = xMap[x];

      final int sx;
      final int sy;
      switch (rotation) {
        case 90:
          sx = orientedY;
          sy = height - 1 - orientedX;
          break;
        case 180:
          sx = width - 1 - orientedX;
          sy = height - 1 - orientedY;
          break;
        case 270:
          sx = width - 1 - orientedY;
          sy = orientedX;
          break;
        default:
          sx = orientedX;
          sy = orientedY;
          break;
      }

      final luma = nv21[sy * rowStride + sx];
      final uvIndex = uvStart + (sy >> 1) * rowStride + (sx & ~1);
      final v = nv21[uvIndex] - 128;
      final u = nv21[uvIndex + 1] - 128;

      // Integer YUV->RGB (BT.601), scaled by 256.
      final r = luma + ((359 * v) >> 8);
      final g = luma - ((88 * u) >> 8) - ((183 * v) >> 8);
      final b = luma + ((454 * u) >> 8);

      final rf = r <= 0 ? 0.0 : (r >= 255 ? 1.0 : r * inv255);
      final gf = g <= 0 ? 0.0 : (g >= 255 ? 1.0 : g * inv255);
      final bf = b <= 0 ? 0.0 : (b >= 255 ? 1.0 : b * inv255);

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
  );
}

class _RefCandidate {
  const _RefCandidate(
    this.index,
    this.classId,
    this.score,
    this.x1,
    this.y1,
    this.x2,
    this.y2,
  );

  final int index;

  final int classId;
  final double score;
  final double x1;
  final double y1;
  final double x2;
  final double y2;
}

class ReferencePostprocessor {
  static const int inputSize = 320;
  static const int candidatesCount = 2100;
  static const int classCount = 25;
  static const int channels = 4 + classCount;
  // Same decode floor as the app (assets/config/safety_thresholds.json).
  static const double confidenceThreshold = 0.10;
  static const double iouThreshold = 0.45;
  static const int maxDetections = 40;

  static const List<String> classNames = [
    'Bike',
    'Building',
    'Car',
    'Person',
    'Stairs',
    'Traffic sign',
    'Electrical Pole',
    'Road',
    'Motorcycle',
    'Dustbin',
    'Dog',
    'Manhole',
    'Tree',
    'Guard rail',
    'Pedestrian crosswalk',
    'Truck',
    'Bus',
    'Bench',
    'Traffic Cone',
    'Fire hydrant',
    'Teraffic Barrel',
    'Plant Pot',
    'Electrical Box',
    'Chair',
    'Bicycle Rack',
  ];

  static List<Map<String, dynamic>> decodeFromFloat32(
    Float32List tensor,
    List<int> shape,
    PreparedYoloInput geometry, {
    void Function(Map<String, Object?> decision)? onDecision,
  }) {
    final channelsFirst =
        shape.length == 3 &&
        shape[0] == 1 &&
        shape[1] == channels &&
        shape[2] == candidatesCount;
    final candidatesFirst =
        shape.length == 3 &&
        shape[0] == 1 &&
        shape[1] == candidatesCount &&
        shape[2] == channels;
    if (!channelsFirst && !candidatesFirst) {
      throw StateError('Unsupported YOLO output shape: $shape');
    }
    if (tensor.length != channels * candidatesCount) {
      throw StateError('Unexpected YOLO output length: ${tensor.length}');
    }

    double value(int channel, int index) => channelsFirst
        ? tensor[channel * candidatesCount + index]
        : tensor[index * channels + channel];

    // Ultralytics exports may return boxes either as normalized [0..1]
    // coordinates or already in 320x320 input pixels. Detect the layout
    // once per output, instead of multiplying every box blindly by 320.
    var largestCoordinate = 0.0;
    for (var i = 0; i < candidatesCount; i += 7) {
      for (var c = 0; c < 4; c++) {
        final coordinate = value(c, i);
        if (coordinate.isFinite) {
          largestCoordinate = math.max(largestCoordinate, coordinate.abs());
        }
      }
    }
    final multiplier = largestCoordinate <= 2.0 ? inputSize.toDouble() : 1.0;

    final candidates = <_RefCandidate>[];
    for (var i = 0; i < candidatesCount; i++) {
      var bestClass = -1;
      var bestScore = confidenceThreshold;
      for (var c = 0; c < classCount; c++) {
        final score = value(c + 4, i);
        if (score.isFinite && score > bestScore) {
          bestScore = score;
          bestClass = c;
        }
      }
      if (bestClass < 0) continue;

      final cx = value(0, i) * multiplier;
      final cy = value(1, i) * multiplier;
      final w = value(2, i) * multiplier;
      final h = value(3, i) * multiplier;
      if (!cx.isFinite ||
          !cy.isFinite ||
          !w.isFinite ||
          !h.isFinite ||
          w <= 0 ||
          h <= 0) {
        continue;
      }

      final x1 = ((cx - w / 2 - geometry.padLeft) / geometry.scale)
          .clamp(0.0, geometry.sourceWidth.toDouble())
          .toDouble();
      final y1 = ((cy - h / 2 - geometry.padTop) / geometry.scale)
          .clamp(0.0, geometry.sourceHeight.toDouble())
          .toDouble();
      final x2 = ((cx + w / 2 - geometry.padLeft) / geometry.scale)
          .clamp(0.0, geometry.sourceWidth.toDouble())
          .toDouble();
      final y2 = ((cy + h / 2 - geometry.padTop) / geometry.scale)
          .clamp(0.0, geometry.sourceHeight.toDouble())
          .toDouble();
      if (x2 - x1 < 1 || y2 - y1 < 1) {
        onDecision?.call({
          'candidate_index': i,
          'class_id': bestClass,
          'confidence': bestScore,
          'reason': 'SUBPIXEL_BOX',
          'bbox': [x1, y1, x2, y2],
        });
        continue;
      }
      candidates.add(_RefCandidate(i, bestClass, bestScore, x1, y1, x2, y2));
    }

    candidates.sort((a, b) => b.score.compareTo(a.score));
    final selected = <_RefCandidate>[];
    for (final candidate in candidates) {
      if (selected.length >= maxDetections) {
        if (onDecision == null) break;
        onDecision({
          'candidate_index': candidate.index,
          'class_id': candidate.classId,
          'confidence': candidate.score,
          'reason': 'MAX_DETECTIONS',
          'bbox': [candidate.x1, candidate.y1, candidate.x2, candidate.y2],
        });
        continue;
      }
      if (selected.any(
        (previous) =>
            previous.classId == candidate.classId &&
            _iou(previous, candidate) > iouThreshold,
      )) {
        onDecision?.call({
          'candidate_index': candidate.index,
          'class_id': candidate.classId,
          'confidence': candidate.score,
          'reason': 'NMS',
          'bbox': [candidate.x1, candidate.y1, candidate.x2, candidate.y2],
        });
        continue;
      }
      onDecision?.call({
        'candidate_index': candidate.index,
        'class_id': candidate.classId,
        'confidence': candidate.score,
        'reason': 'SELECTED',
        'bbox': [candidate.x1, candidate.y1, candidate.x2, candidate.y2],
      });
      selected.add(candidate);
    }

    return selected
        .map(
          (item) => <String, dynamic>{
            'class_name': classNames[item.classId],
            'confidence': item.score,
            'bbox': [item.x1, item.y1, item.x2, item.y2],
          },
        )
        .toList(growable: false);
  }

  static double _iou(_RefCandidate a, _RefCandidate b) {
    final width = math.max(0.0, math.min(a.x2, b.x2) - math.max(a.x1, b.x1));
    final height = math.max(0.0, math.min(a.y2, b.y2) - math.max(a.y1, b.y1));
    final intersection = width * height;
    final areaA = (a.x2 - a.x1) * (a.y2 - a.y1);
    final areaB = (b.x2 - b.x1) * (b.y2 - b.y1);
    final union = areaA + areaB - intersection;
    return union > 0 ? intersection / union : 0.0;
  }
}
