import 'dgis_client.dart';
import 'geo.dart';

/// A piece of the route line that 2GIS marked with its own style.
class PathSection {
  const PathSection(this.style, this.start, this.end);

  /// "normal", "crosswalk", "stairway", "park_path"...
  final String style;

  /// Indexes of its first and last point in the route line.
  final int start, end;
}

/// For walking routes 2GIS sends only "start" and "finish" (all 6 routes
/// checked in December 2026), so turns are read from the bends of the line,
/// crossings and stairs from its styles. Crossings are only those 2GIS marked:
/// on one 2.2 km route it marked 1 of 7 roads, so silence is not "no road".
List<RouteStep> stepsFromLine(List<LatLng> path, List<PathSection> sections) {
  final along = cumulativeDistances(path);
  final found = <({int index, String text})>[
    ..._turns(path, along),
    ..._sections(along, sections, 'crosswalk', 'переход через дорогу'),
    ..._sections(along, sections, 'stairway', 'лестница'),
  ];
  // At the same point the turn comes first, as it was added first.
  final order = List.generate(found.length, (i) => i)
    ..sort((a, b) {
      final byPlace = found[a].index.compareTo(found[b].index);
      return byPlace != 0 ? byPlace : a.compareTo(b);
    });
  return [
    for (final i in order)
      RouteStep(
        location: path[found[i].index],
        pathIndex: found[i].index,
        instruction: found[i].text,
      ),
  ];
}

/// Pieces of one crossing (a safety island between them) are said once.
const _sameSectionMeters = 10.0;

Iterable<({int index, String text})> _sections(
  List<double> along,
  List<PathSection> sections,
  String style,
  String text,
) sync* {
  double? lastEnd;
  for (final section in sections.where((s) => s.style == style)) {
    if (lastEnd == null ||
        along[section.start] - lastEnd > _sameSectionMeters) {
      yield (index: section.start, text: text);
    }
    lastEnd = along[section.end];
  }
}

/// Bends closer than this are one turn: a rounded corner, or a step aside
/// that comes back to the same direction and is not a turn at all.
const _sameTurnMeters = 8.0;

/// Smaller bends are drawing noise.
const _minBendDegrees = 5.0;

/// The change of direction worth saying.
const _minTurnDegrees = 45.0, _turnBackDegrees = 150.0;

/// The line begins at the GPS position and first steps onto the nearest path;
/// the direction to start in is said separately.
const _skipStartMeters = 10.0;

Iterable<({int index, String text})> _turns(
  List<LatLng> path,
  List<double> along,
) sync* {
  // Points of the line without repeats, which have no direction.
  final points = <int>[];
  for (var i = 0; i < path.length; i++) {
    if (points.isEmpty || along[i] - along[points.last] >= 0.5) points.add(i);
  }
  double bend(int i) => _turn(
    bearingDegrees(path[points[i - 1]], path[points[i]]),
    bearingDegrees(path[points[i]], path[points[i + 1]]),
  );
  var i = 1;
  while (i < points.length - 1) {
    if (bend(i).abs() < _minBendDegrees) {
      i++;
      continue;
    }
    final first = points[i];
    var last = first;
    for (i++; i < points.length - 1; i++) {
      if (along[points[i]] - along[last] > _sameTurnMeters) break;
      if (bend(i).abs() >= _minBendDegrees) last = points[i];
    }
    if (along[first] < _skipStartMeters) continue;
    final before = _pointAt(path, along, along[first] - _sameTurnMeters);
    final after = _pointAt(path, along, along[last] + _sameTurnMeters);
    final angle = _turn(
      bearingDegrees(before, path[first]),
      bearingDegrees(path[last], after),
    );
    if (angle.abs() < _minTurnDegrees) continue;
    yield (
      index: first,
      text: angle.abs() >= _turnBackDegrees
          ? 'разворот'
          : angle > 0
          ? 'поворот направо'
          : 'поворот налево',
    );
  }
}

/// From one bearing to another, degrees: -180..180, right is positive.
double _turn(double from, double to) => (to - from + 540) % 360 - 180;

LatLng _pointAt(List<LatLng> path, List<double> along, double meters) {
  if (meters <= 0) return path.first;
  for (var i = 1; i < path.length; i++) {
    if (along[i] < meters) continue;
    final t = (meters - along[i - 1]) / (along[i] - along[i - 1]);
    final a = path[i - 1], b = path[i];
    return LatLng(a.lat + (b.lat - a.lat) * t, a.lon + (b.lon - a.lon) * t);
  }
  return path.last;
}
