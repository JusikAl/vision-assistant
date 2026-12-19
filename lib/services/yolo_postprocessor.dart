import 'dart:math' as math;
import 'dart:typed_data';

import 'yolo_preprocessor.dart';

class _Candidate {
  const _Candidate(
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

class YoloPostprocessor {
  /// Defaults of the 320 model. The decoder takes the actual input size from
  /// [PreparedYoloInput.inputWidth] and [PreparedYoloInput.inputHeight] and
  /// the candidate count from them ([yoloAnchorCountFor]), so a 416 or a
  /// 256 x 416 model decodes the same way.
  static const int inputSize = kYoloDefaultInputSide;
  static const int candidatesCount = 2100;
  static const int classCount = 25;
  static const int channels = 4 + classCount;

  /// Decode floor, `decode.confidence` of assets/config/safety_thresholds.json
  /// (test/safety_config_test.dart keeps them equal). Per-class warning
  /// thresholds are applied after decoding, in SafetyService.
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

  // Compatibility with older call sites (channels-first Float32 buffer).
  static List<Map<String, dynamic>> decode(
    Uint8List outputBytes,
    PreparedYoloInput geometry,
  ) {
    final anchors = yoloAnchorCountFor(
      geometry.inputWidth,
      geometry.inputHeight,
    );
    final count = channels * anchors;
    if (outputBytes.lengthInBytes != count * Float32List.bytesPerElement) {
      throw StateError(
        'Unexpected YOLO output byte count: ${outputBytes.lengthInBytes}',
      );
    }
    final values = Float32List.view(
      outputBytes.buffer,
      outputBytes.offsetInBytes,
      count,
    );
    return decodeFromFloat32(values, [1, channels, anchors], geometry);
  }

  static List<Map<String, dynamic>> decodeFromFloat32(
    Float32List tensor,
    List<int> shape,
    PreparedYoloInput geometry, {
    void Function(Map<String, Object?> decision)? onDecision,
  }) {
    final candidatesCount = yoloAnchorCountFor(
      geometry.inputWidth,
      geometry.inputHeight,
    );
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
    // coordinates (x and width over the input width, y and height over the
    // input height) or already in input pixels. Detect the layout once per
    // output, instead of multiplying every box blindly by the input size.
    var largestCoordinate = 0.0;
    for (var i = 0; i < candidatesCount; i += 7) {
      for (var c = 0; c < 4; c++) {
        final coordinate = value(c, i);
        if (coordinate.isFinite) {
          largestCoordinate = math.max(largestCoordinate, coordinate.abs());
        }
      }
    }
    final normalized = largestCoordinate <= 2.0;
    final xMultiplier = normalized ? geometry.inputWidth.toDouble() : 1.0;
    final yMultiplier = normalized ? geometry.inputHeight.toDouble() : 1.0;

    // Best class per candidate. Classes are visited in ascending order for
    // every candidate (strict '>'), so ties resolve exactly as before; the
    // channels-first layout is scanned row by row over contiguous memory
    // instead of 52 500 strided reads through a closure.
    if (_bestScores.length < candidatesCount) {
      _bestScores = Float64List(candidatesCount);
      _bestClasses = Int32List(candidatesCount);
    }
    final bestScores = _bestScores
      ..fillRange(0, candidatesCount, confidenceThreshold);
    final bestClasses = _bestClasses..fillRange(0, candidatesCount, -1);
    if (channelsFirst) {
      for (var c = 0; c < classCount; c++) {
        final row = (c + 4) * candidatesCount;
        for (var i = 0; i < candidatesCount; i++) {
          final score = tensor[row + i];
          if (score > bestScores[i] && score.isFinite) {
            bestScores[i] = score;
            bestClasses[i] = c;
          }
        }
      }
    } else {
      for (var i = 0; i < candidatesCount; i++) {
        final base = i * channels + 4;
        var best = confidenceThreshold;
        var bestClass = -1;
        for (var c = 0; c < classCount; c++) {
          final score = tensor[base + c];
          if (score > best && score.isFinite) {
            best = score;
            bestClass = c;
          }
        }
        bestScores[i] = best;
        bestClasses[i] = bestClass;
      }
    }

    final candidates = <_Candidate>[];
    for (var i = 0; i < candidatesCount; i++) {
      final bestClass = bestClasses[i];
      if (bestClass < 0) continue;
      final bestScore = bestScores[i];

      final cx = value(0, i) * xMultiplier;
      final cy = value(1, i) * yMultiplier;
      final w = value(2, i) * xMultiplier;
      final h = value(3, i) * yMultiplier;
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
      candidates.add(_Candidate(i, bestClass, bestScore, x1, y1, x2, y2));
    }

    candidates.sort((a, b) => b.score.compareTo(a.score));
    final selected = <_Candidate>[];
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

  // Reused scratch (one decode at a time per isolate), grown for a larger
  // input. Float64 keeps the comparison in double precision, as the
  // previous local variables did.
  static Float64List _bestScores = Float64List(candidatesCount);
  static Int32List _bestClasses = Int32List(candidatesCount);

  static double _iou(_Candidate a, _Candidate b) {
    final width = math.max(0.0, math.min(a.x2, b.x2) - math.max(a.x1, b.x1));
    final height = math.max(0.0, math.min(a.y2, b.y2) - math.max(a.y1, b.y1));
    final intersection = width * height;
    final areaA = (a.x2 - a.x1) * (a.y2 - a.y1);
    final areaB = (b.x2 - b.x1) * (b.y2 - b.y1);
    final union = areaA + areaB - intersection;
    return union > 0 ? intersection / union : 0.0;
  }
}
