import 'dart:typed_data';

import 'yolo_postprocessor.dart';

/// A known answer for the GPU engine. Phone graphics drivers sometimes compute
/// a network wrong without reporting an error, so before the GPU may answer a
/// camera frame it runs three pictures ([yoloCheckInput]), and its whole output
/// is compared with the one the same model gave on a computer
/// (tool/gpu_check_asset.py writes that file).

/// Found by the search in tool/gpu_check_asset.py: the model sees an object in
/// each of these pictures (confidence 0.47-0.61), so the check covers the
/// classes and not only the boxes. Three different ones reach more of the
/// network, and a driver that is wrong only sometimes has to be right three
/// times.
const yoloCheckSeeds = [17, 2154, 691];

/// Coloured rectangles in pseudo-random places: the same numbers on every
/// device, without shipping a photo.
Float32List yoloCheckInput({
  required int width,
  required int height,
  required bool nhwc,
  required int seed,
}) {
  var state = seed;
  int next(int below) {
    state = (state * 1103515245 + 12345) & 0x7fffffff;
    return (state >> 8) % below;
  }

  final pixels = Uint8List(width * height * 3)
    ..fillRange(0, width * height * 3, 114);
  for (var i = 0; i < 48; i++) {
    final w = 6 + next(width ~/ 2), h = 6 + next(height ~/ 2);
    final left = next(width - 5), top = next(height - 5);
    final color = [next(256), next(256), next(256)];
    for (var y = top; y < top + h && y < height; y++) {
      for (var x = left; x < left + w && x < width; x++) {
        pixels.setAll((y * width + x) * 3, color);
      }
    }
  }
  final input = Float32List(pixels.length);
  final plane = width * height;
  for (var i = 0; i < plane; i++) {
    for (var c = 0; c < 3; c++) {
      input[nhwc ? i * 3 + c : c * plane + i] = pixels[i * 3 + c] / 255;
    }
  }
  return input;
}

/// The expected output is stored as 16-bit integers of this many steps per
/// unit (confidences 0..1, boxes 0..about 1.3 of the input size).
const yoloCheckScale = 20000;

/// How far an engine's answer is from the expected one.
class YoloCheckResult {
  const YoloCheckResult({
    required this.confidenceError,
    required this.boxError,
    required this.finite,
  });

  /// Compares a channels-first output [1, 4 + classes, anchors].
  factory YoloCheckResult.of(Float32List actual, Int16List expected) {
    const channels = YoloPostprocessor.channels;
    if (actual.length != expected.length || actual.length % channels != 0) {
      throw ArgumentError('Expected ${expected.length} values');
    }
    final anchors = actual.length ~/ channels;
    var confidenceError = 0.0, boxError = 0.0;
    for (var a = 0; a < anchors; a++) {
      var best = 0.0;
      for (var c = 4; c < channels; c++) {
        final i = c * anchors + a;
        final want = expected[i] / yoloCheckScale;
        if (want > best) best = want;
        final error = (actual[i] - want).abs();
        if (!error.isFinite) return _broken;
        if (error > confidenceError) confidenceError = error;
      }
      for (var c = 0; c < 4; c++) {
        final i = c * anchors + a;
        final error = (actual[i] - expected[i] / yoloCheckScale).abs();
        if (!error.isFinite) return _broken;
        // Boxes nobody would look at may differ more.
        if (best >= _boxConfidence && error > boxError) boxError = error;
      }
    }
    return YoloCheckResult(
      confidenceError: confidenceError,
      boxError: boxError,
      finite: true,
    );
  }

  static const _broken = YoloCheckResult(
    confidenceError: double.infinity,
    boxError: double.infinity,
    finite: false,
  );

  /// The decoder keeps boxes from 0.10 up.
  static const _boxConfidence = 0.05;

  /// 16-bit arithmetic on the PC stays well inside these limits
  /// (results/gpu_engine/README.md).
  static const maxConfidenceError = 0.02, maxBoxError = 0.01;

  /// Largest confidence difference over all boxes and classes.
  final double confidenceError;

  /// Largest box side difference (share of the input size) of the boxes with
  /// a visible confidence.
  final double boxError;
  final bool finite;

  bool get passed =>
      finite &&
      confidenceError <= maxConfidenceError &&
      boxError <= maxBoxError;

  @override
  String toString() =>
      'confidence error ${confidenceError.toStringAsFixed(4)}, '
      'box error ${boxError.toStringAsFixed(4)}';
}
