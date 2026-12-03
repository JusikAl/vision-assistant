import 'package:flutter/foundation.dart';

/// One object found by YOLO (on the phone or on the LAN server).
///
/// Raw detections are JSON-like maps: `class_name`, `confidence`, `bbox`
/// (x1, y1, x2, y2 in image pixels, origin top-left) and an optional
/// experimental `distance_m`. They are parsed once into this type for the
/// screen, distance estimation, cropping and tools. SafetyService keeps its
/// own validation of the raw maps, because it records a diagnostic reason
/// for every rejected entry.
@immutable
class Detection {
  const Detection({
    required this.className,
    required this.confidence,
    required this.box,
    this.distanceM,
  });

  /// YOLO class name as sent, e.g. "person" or "traffic cone".
  final String className;

  /// 0..1.
  final double confidence;

  /// x1, y1, x2, y2 in image pixels; finite, x2 > x1, y2 > y1.
  final List<double> box;

  /// Experimental server depth; null when absent or not a finite number.
  final double? distanceM;

  double get left => box[0];
  double get top => box[1];
  double get right => box[2];
  double get bottom => box[3];

  /// Null for anything that is not a well-formed detection.
  static Detection? tryParse(Object? raw) {
    if (raw is! Map) return null;
    final name = raw['class_name'];
    final confidence = raw['confidence'];
    final bbox = raw['bbox'];
    if (name is! String ||
        name.trim().isEmpty ||
        confidence is! num ||
        !confidence.isFinite ||
        confidence < 0 ||
        confidence > 1 ||
        bbox is! List ||
        bbox.length != 4 ||
        bbox.any((value) => value is! num || !value.isFinite)) {
      return null;
    }
    final box = [for (final value in bbox) (value as num).toDouble()];
    if (box[2] <= box[0] || box[3] <= box[1]) return null;
    final distance = raw['distance_m'];
    return Detection(
      className: name.trim(),
      confidence: confidence.toDouble(),
      box: List.unmodifiable(box),
      distanceM: distance is num && distance.isFinite
          ? distance.toDouble()
          : null,
    );
  }

  /// Well-formed entries of [raw], at most [max] (bounded work on a
  /// malformed server reply).
  static List<Detection> parseAll(Iterable<Object?> raw, {int max = 80}) =>
      List.unmodifiable(raw.take(max).map(tryParse).whereType<Detection>());

  Map<String, Object> toJson() => {
    'class_name': className,
    'confidence': confidence,
    'bbox': box,
    'distance_m': ?distanceM,
  };

  @override
  String toString() =>
      'Detection($className, ${confidence.toStringAsFixed(2)}, $box)';
}
