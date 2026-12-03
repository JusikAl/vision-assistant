import 'dart:math' as math;
import 'dart:typed_data';

import 'package:image/image.dart' as img;

import '../core/detection.dart';

/// Normalized box (0..1) in the oriented camera frame.
class NormalizedBox {
  const NormalizedBox(this.left, this.top, this.right, this.bottom);
  final double left, top, right, bottom;
  double get area => (right - left) * (bottom - top);
}

/// Largest fresh YOLO box of [className] in [detections], normalized.
NormalizedBox? largestBox(
  List<Detection> detections,
  String className,
  int imageWidth,
  int imageHeight, {
  double minConfidence = 0.4,
}) {
  if (imageWidth <= 0 || imageHeight <= 0) return null;
  NormalizedBox? best;
  for (final detection in detections) {
    if (detection.className.toLowerCase() != className.toLowerCase() ||
        detection.confidence < minConfidence) {
      continue;
    }
    final candidate = NormalizedBox(
      (detection.left / imageWidth).clamp(0, 1).toDouble(),
      (detection.top / imageHeight).clamp(0, 1).toDouble(),
      (detection.right / imageWidth).clamp(0, 1).toDouble(),
      (detection.bottom / imageHeight).clamp(0, 1).toDouble(),
    );
    if (candidate.area <= 0) continue;
    if (best == null || candidate.area > best.area) best = candidate;
  }
  return best;
}

/// Crops [jpeg] to [box] plus [margin] (fraction of the box size on each
/// side). Returns the original when the crop would not help (tiny or almost
/// the whole frame). Pure and synchronous: run it in an isolate.
Uint8List cropJpeg(Uint8List jpeg, NormalizedBox box, {double margin = 0.15}) {
  final image = img.decodeJpg(jpeg);
  if (image == null) throw const FormatException('Invalid JPEG');
  final w = box.right - box.left, h = box.bottom - box.top;
  final left = math.max(0.0, box.left - w * margin);
  final top = math.max(0.0, box.top - h * margin);
  final right = math.min(1.0, box.right + w * margin);
  final bottom = math.min(1.0, box.bottom + h * margin);
  final x = (left * image.width).floor(), y = (top * image.height).floor();
  final cw = ((right - left) * image.width).ceil();
  final ch = ((bottom - top) * image.height).ceil();
  if (cw < 32 || ch < 32 || (right - left) * (bottom - top) > 0.8) return jpeg;
  final cropped = img.copyCrop(
    image,
    x: x,
    y: y,
    width: math.min(cw, image.width - x),
    height: math.min(ch, image.height - y),
  );
  return Uint8List.fromList(img.encodeJpg(cropped, quality: 90));
}
