import 'dgis_client.dart';
import 'geo.dart';

class LocationFix {
  const LocationFix(
    this.position, {
    this.accuracy = 10,
    this.heading,
    this.speed = 0,
    this.compassHeading,
  });
  final LatLng position;

  /// Horizontal accuracy radius, meters.
  final double accuracy;

  /// Course over ground (degrees), meaningful only while walking.
  final double? heading;
  final double speed;

  /// Direction the phone faces (compass), usable while standing still.
  final double? compassHeading;

  /// Heading from GPS is valid only while moving.
  double? get walkingHeading =>
      heading != null && heading! >= 0 && speed >= 0.7 ? heading : null;

  /// Walking course first (it is where the user actually goes), else compass.
  double? get bestHeading => walkingHeading ?? compassHeading;

  LocationFix withCompass(double? compass) => LocationFix(
    position,
    accuracy: accuracy,
    heading: heading,
    speed: speed,
    compassHeading: compass,
  );
}

enum GuideEvent { none, instruction, offRoute, arrived }

class GuideUpdate {
  const GuideUpdate(this.event, [this.message = '']);
  final GuideEvent event;
  final String message;
}

/// Turn-by-turn voice guidance over a walking route. Pure logic: positions in,
/// phrases out. GPS error is 5–15 m, so the last meters are left to the camera.
///
/// Progress is measured along the route line, not by straight-line distance
/// to the maneuver points: on a route that doubles back (around a fence, to
/// an underpass) a later turn can be nearer in a straight line than the next
/// one, and must not be announced first.
class RouteGuide {
  RouteGuide({
    required this.route,
    required this.destination,
    required this.destinationName,
    this.maneuverRadius = 15,
    this.preAnnounceRadius = 40,
    this.offRouteMeters = 40,
    this.arrivalRadius = 20,
    this.maxAccuracy = 50,
  }) : _cumulative = cumulativeDistances(route.path) {
    _stepAlong = [
      for (final step in route.steps)
        step.pathIndex != null &&
                step.pathIndex! >= 0 &&
                step.pathIndex! < _cumulative.length
            ? _cumulative[step.pathIndex!]
            : projectOntoPolyline(
                    step.location,
                    route.path,
                    _cumulative,
                  )?.along ??
                  0,
    ];
  }

  final WalkingRoute route;
  final LatLng destination;
  final String destinationName;
  final double maneuverRadius,
      preAnnounceRadius,
      offRouteMeters,
      arrivalRadius,
      maxAccuracy;

  /// Meters along [WalkingRoute.path] at each point, and at each step.
  final List<double> _cumulative;
  late final List<double> _stepAlong;

  /// How far along the route the user is, meters.
  double _progress = 0;

  /// The match window around [_progress]: a little back (GPS jitter, a step
  /// back) and far enough ahead for a GPS gap, but not onto a leg that
  /// passes nearby much later.
  static const _windowBack = 40.0, _windowAhead = 120.0;

  /// Step 0 is the departure; it is spoken when the route starts.
  int _next = 1;
  final Set<int> _preAnnounced = {};
  int _offRouteFixes = 0;
  bool _finished = false;
  bool get finished => _finished;

  /// First phrase when guidance begins.
  String get introduction {
    final first = route.steps.isNotEmpty ? route.steps.first.instruction : '';
    final start = _usable(first) ? ' $first.' : '';
    return 'Маршрут до цели: ${spokenDistance(route.totalDistance)}.$start';
  }

  GuideUpdate onFix(LocationFix fix) {
    if (_finished || fix.accuracy > maxAccuracy) {
      return const GuideUpdate(GuideEvent.none);
    }
    final here = fix.position;
    final toTarget = distanceMeters(here, destination);
    if (toTarget <= arrivalRadius + _slack(fix)) {
      _finished = true;
      final heading = fix.bestHeading;
      final side = heading == null
          ? ''
          : ', ${relativeDirection(heading, bearingDegrees(here, destination))}';
      return GuideUpdate(
        GuideEvent.arrived,
        'Вы рядом с целью: $destinationName, примерно ${spokenDistance(toTarget)}$side. '
        'Точность GPS ограничена. Включите обнаружение, чтобы найти вход.',
      );
    }

    if (distanceToPolyline(here, route.path) > offRouteMeters + _slack(fix)) {
      if (++_offRouteFixes >= 2) {
        _offRouteFixes = 0;
        return const GuideUpdate(
          GuideEvent.offRoute,
          'Вы отошли от маршрута. Перестраиваю.',
        );
      }
      return const GuideUpdate(GuideEvent.none);
    }
    _offRouteFixes = 0;
    _progress = _alongRoute(here, fix);

    // A maneuver passed long ago (a GPS gap) is skipped silently; one passed
    // just now is still spoken: the user may need to turn back to it.
    while (_next < route.steps.length &&
        _stepAlong[_next] < _progress - preAnnounceRadius) {
      _next++;
    }
    if (_next >= route.steps.length) return const GuideUpdate(GuideEvent.none);
    final step = route.steps[_next];
    final toStep = _stepAlong[_next] - _progress;
    if (toStep <= maneuverRadius) {
      _next++;
      if (_usable(step.instruction)) {
        return GuideUpdate(GuideEvent.instruction, '${step.instruction}.');
      }
    } else if (toStep <= preAnnounceRadius &&
        _usable(step.instruction) &&
        _preAnnounced.add(_next)) {
      return GuideUpdate(
        GuideEvent.instruction,
        'Через ${spokenDistance(toStep)}: ${step.instruction}.',
      );
    }
    return const GuideUpdate(GuideEvent.none);
  }

  double _slack(LocationFix fix) => fix.accuracy.clamp(0, 20).toDouble();

  /// Whether [fix] is near the route line (inaccurate fixes count as near:
  /// they cannot show that the user left it).
  bool isOnRoute(LocationFix fix) =>
      fix.accuracy > maxAccuracy ||
      distanceToPolyline(fix.position, route.path) <=
          offRouteMeters + _slack(fix);

  /// Progress of [here]: the nearest route point near the last progress, or,
  /// when the user is not near that part (a long GPS gap), anywhere.
  double _alongRoute(LatLng here, LocationFix fix) {
    final near = projectOntoPolyline(
      here,
      route.path,
      _cumulative,
      minAlong: _progress - _windowBack,
      maxAlong: _progress + _windowAhead,
    );
    if (near != null && near.distance <= offRouteMeters + _slack(fix)) {
      return near.along;
    }
    return projectOntoPolyline(here, route.path, _cumulative)?.along ??
        _progress;
  }

  static bool _usable(String instruction) {
    final text = instruction.trim().toLowerCase();
    return text.isNotEmpty && text != 'start' && text != 'finish';
  }
}
