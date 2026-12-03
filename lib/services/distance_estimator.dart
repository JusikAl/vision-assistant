import 'dart:math' as math;

import 'navigation/compass.dart';
import 'navigation/geo.dart' show plural;
import 'safety_service.dart';

/// On-demand distance ("сколько до препятствия") from geometry, not a model:
/// the bottom of an object standing on the ground, the camera tilt and the
/// camera field of view give the ground distance for a phone held at chest
/// height. Error grows with distance and with the true holding height, so the
/// answer is always approximate and never feeds automatic warnings.
class DistanceEstimator {
  const DistanceEstimator({
    this.cameraHeight = 1.3,
    this.maxRoll = 20,
    this.maxDistance = 10,
  });

  /// Height of the phone above the ground, meters.
  final double cameraHeight;
  final double maxRoll;
  final double maxDistance;

  /// Below this angle under the horizon the ground distance is too uncertain.
  static const _minDepression = 3.0;

  /// A box whose bottom is this close to the frame edge is cut off.
  static const _clippedBottom = 0.98;

  /// Ground distance (m) to a point at normalized image row [y] (0 top,
  /// 1 bottom), or null when the ray does not meet the ground near enough.
  double? groundDistance({
    required double y,
    required double pitch,
    required double verticalFov,
  }) {
    final halfFov = verticalFov / 2 * math.pi / 180;
    final below = math.atan((y - 0.5) * 2 * math.tan(halfFov));
    final depression = -pitch * math.pi / 180 + below;
    if (depression <= _minDepression * math.pi / 180) return null;
    return cameraHeight / math.tan(depression);
  }

  String describe({
    required List<dynamic> detections,
    required int imageWidth,
    required int imageHeight,
    required CameraTilt? tilt,
    required double verticalFov,
  }) {
    if (tilt == null) {
      return 'Не удалось определить наклон телефона. '
          'Держите телефон вертикально, камерой вперёд.';
    }
    if (tilt.roll.abs() > maxRoll) {
      return 'Держите телефон ровно, без наклона вбок, и спросите снова.';
    }
    final target = _target(detections, imageWidth, imageHeight);
    if (target == null) {
      return 'Перед камерой нет объектов, до которых можно оценить расстояние.';
    }
    final side = target.cx < 1 / 3
        ? 'слева'
        : target.cx > 2 / 3
        ? 'справа'
        : 'впереди';
    final clipped = target.bottom >= _clippedBottom;
    final distance = groundDistance(
      y: clipped ? 1 : target.bottom,
      pitch: tilt.pitch,
      verticalFov: verticalFov,
    );
    final name = _capitalize(target.name);
    if (distance == null) {
      return '$name $side. Расстояние оценить не могу: '
          'наклоните камеру немного вниз, чтобы был виден низ предмета.';
    }
    if (distance > maxDistance) {
      return '$name $side, дальше ${spokenMeters(maxDistance)}.';
    }
    if (clipped) {
      return '$name $side, ближе ${spokenMeters(distance, genitive: true)}. '
          'Осторожно.';
    }
    return '$name $side, примерно ${spokenMeters(distance)}.';
  }

  /// "полметра", "1,5 метра", "3 метра", "7 метров".
  static String spokenMeters(double meters, {bool genitive = false}) {
    final rounded = meters < 2
        ? math.max(0.5, (meters * 2).round() / 2)
        : meters.roundToDouble();
    if (rounded == 0.5) return genitive ? 'полуметра' : 'полметра';
    if (rounded != rounded.roundToDouble()) {
      return '${rounded.toStringAsFixed(1).replaceAll('.', ',')} метра';
    }
    final n = rounded.toInt();
    if (genitive) return '$n ${n == 1 ? 'метра' : 'метров'}';
    return '$n ${plural(n, 'метр', 'метра', 'метров')}';
  }

  /// Nearest known obstacle in the central band, else the nearest anywhere.
  _Target? _target(List<dynamic> detections, int width, int height) {
    if (width <= 0 || height <= 0) return null;
    final candidates = <_Target>[];
    for (final detection in detections) {
      if (detection is! Map) continue;
      final className = detection['class_name']?.toString() ?? '';
      final name = SafetyService.spokenName(className);
      final threshold =
          SafetyService.minConfidence(
            className.trim().toLowerCase() == 'teraffic barrel'
                ? 'traffic barrel'
                : className,
          ) ??
          1;
      final confidence = detection['confidence'];
      final box = detection['bbox'];
      if (name == null ||
          confidence is! num ||
          confidence < threshold ||
          box is! List ||
          box.length != 4 ||
          box.any((v) => v is! num || !v.isFinite)) {
        continue;
      }
      final x1 = (box[0] as num) / width, x2 = (box[2] as num) / width;
      final y1 = (box[1] as num) / height, y2 = (box[3] as num) / height;
      if (x1 < 0 || y1 < 0 || x2 > 1.001 || y2 > 1.001 || x2 <= x1) continue;
      if (y2 <= y1) continue;
      candidates.add(_Target(name, (x1 + x2) / 2, y2.clamp(0, 1).toDouble()));
    }
    if (candidates.isEmpty) return null;
    int nearestFirst(_Target a, _Target b) => b.bottom.compareTo(a.bottom);
    final central = candidates.where((t) => (t.cx - 0.5).abs() <= 0.25);
    return ((central.isNotEmpty ? central.toList() : candidates)
          ..sort(nearestFirst))
        .first;
  }

  static String _capitalize(String text) =>
      text.isEmpty ? text : text[0].toUpperCase() + text.substring(1);
}

class _Target {
  const _Target(this.name, this.cx, this.bottom);
  final String name;
  final double cx, bottom;
}
