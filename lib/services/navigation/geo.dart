import 'dart:math' as math;

/// WGS84 point. 2GIS uses "lon, lat" order in requests; keep names explicit.
class LatLng {
  const LatLng(this.lat, this.lon);
  final double lat, lon;

  @override
  String toString() => 'LatLng($lat, $lon)';
}

const _earthRadiusM = 6371000.0;
double _rad(double deg) => deg * math.pi / 180;

/// Great-circle distance in meters.
double distanceMeters(LatLng a, LatLng b) {
  final dLat = _rad(b.lat - a.lat), dLon = _rad(b.lon - a.lon);
  final h =
      math.pow(math.sin(dLat / 2), 2) +
      math.cos(_rad(a.lat)) *
          math.cos(_rad(b.lat)) *
          math.pow(math.sin(dLon / 2), 2);
  return 2 * _earthRadiusM * math.asin(math.min(1, math.sqrt(h)));
}

/// Initial bearing from [a] to [b], degrees clockwise from north (0..360).
double bearingDegrees(LatLng a, LatLng b) {
  final y = math.sin(_rad(b.lon - a.lon)) * math.cos(_rad(b.lat));
  final x =
      math.cos(_rad(a.lat)) * math.sin(_rad(b.lat)) -
      math.sin(_rad(a.lat)) *
          math.cos(_rad(b.lat)) *
          math.cos(_rad(b.lon - a.lon));
  return (math.atan2(y, x) * 180 / math.pi + 360) % 360;
}

/// Shortest distance from [p] to the polyline, meters (local flat projection;
/// accurate enough for walking-scale segments).
double distanceToPolyline(LatLng p, List<LatLng> line) {
  if (line.isEmpty) return double.infinity;
  if (line.length == 1) return distanceMeters(p, line.first);
  final k = math.cos(_rad(p.lat));
  (double, double) xy(LatLng q) => (
    _rad(q.lon - p.lon) * k * _earthRadiusM,
    _rad(q.lat - p.lat) * _earthRadiusM,
  );
  var best = double.infinity;
  for (var i = 0; i + 1 < line.length; i++) {
    final (ax, ay) = xy(line[i]);
    final (bx, by) = xy(line[i + 1]);
    final dx = bx - ax, dy = by - ay;
    final len2 = dx * dx + dy * dy;
    final t = len2 == 0 ? 0.0 : (-(ax * dx + ay * dy) / len2).clamp(0.0, 1.0);
    final cx = ax + t * dx, cy = ay + t * dy;
    best = math.min(best, math.sqrt(cx * cx + cy * cy));
  }
  return best;
}

/// Distance along [line] at each of its points, meters (first is 0).
List<double> cumulativeDistances(List<LatLng> line) {
  final result = <double>[];
  var sum = 0.0;
  for (var i = 0; i < line.length; i++) {
    if (i > 0) sum += distanceMeters(line[i - 1], line[i]);
    result.add(sum);
  }
  return result;
}

/// The point of [line] nearest to [p]: how far from [p] it is and how far
/// along the line. Only segments that overlap [minAlong]..[maxAlong] (meters
/// along the line, see [cumulativeDistances]) are considered, so a route that
/// doubles back on itself is matched near the user's last progress. With
/// [expected], a point further along or back from it must also be closer to
/// [p]: by [jumpCost] meters for every meter of the jump.
({double distance, double along})? projectOntoPolyline(
  LatLng p,
  List<LatLng> line,
  List<double> cumulative, {
  double minAlong = double.negativeInfinity,
  double maxAlong = double.infinity,
  double? expected,
  double jumpCost = 0.2,
}) {
  if (line.isEmpty || cumulative.length != line.length) return null;
  if (line.length == 1) {
    return (distance: distanceMeters(p, line.first), along: 0);
  }
  final k = math.cos(_rad(p.lat));
  (double, double) xy(LatLng q) => (
    _rad(q.lon - p.lon) * k * _earthRadiusM,
    _rad(q.lat - p.lat) * _earthRadiusM,
  );
  ({double distance, double along})? best;
  var bestCost = double.infinity;
  for (var i = 0; i + 1 < line.length; i++) {
    if (cumulative[i + 1] < minAlong || cumulative[i] > maxAlong) continue;
    final (ax, ay) = xy(line[i]);
    final (bx, by) = xy(line[i + 1]);
    final dx = bx - ax, dy = by - ay;
    final len2 = dx * dx + dy * dy;
    final t = len2 == 0 ? 0.0 : (-(ax * dx + ay * dy) / len2).clamp(0.0, 1.0);
    final cx = ax + t * dx, cy = ay + t * dy;
    final distance = math.sqrt(cx * cx + cy * cy);
    final along = cumulative[i] + t * (cumulative[i + 1] - cumulative[i]);
    final cost = expected == null
        ? distance
        : distance + (along - expected).abs() * jumpCost;
    if (cost < bestCost) {
      bestCost = cost;
      best = (distance: distance, along: along);
    }
  }
  return best;
}

/// Spoken direction of [targetBearing] relative to the walking [heading].
String relativeDirection(double heading, double targetBearing) {
  final diff = ((targetBearing - heading + 540) % 360) - 180; // -180..180
  final a = diff.abs();
  if (a <= 25) return 'прямо впереди';
  if (a >= 155) return 'позади вас';
  final side = diff > 0 ? 'справа' : 'слева';
  return a <= 65 ? 'впереди $side' : (a <= 115 ? side : 'сзади $side');
}

/// Rounded distance for speech: "40 метров", "350 метров", "1,2 километра".
String spokenDistance(double meters) {
  if (meters >= 1000) {
    final km = (meters / 100).round() / 10;
    final text = km == km.roundToDouble()
        ? km.toInt().toString()
        : km.toStringAsFixed(1).replaceAll('.', ',');
    if (km != km.roundToDouble()) return '$text километра';
    return '$text ${plural(km.toInt(), 'километр', 'километра', 'километров')}';
  }
  final step = meters < 100 ? 10 : 50;
  final rounded = math.max(step, (meters / step).round() * step);
  return '$rounded ${plural(rounded, 'метр', 'метра', 'метров')}';
}

String plural(int n, String one, String few, String many) {
  final mod10 = n % 10, mod100 = n % 100;
  if (mod10 == 1 && mod100 != 11) return one;
  if (mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14)) return few;
  return many;
}
