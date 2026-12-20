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

  /// Step 0 is the departure; it is spoken when the route starts. The next
  /// one is named ahead only after the one before it is reached.
  int _next = 1;

  /// Steps already named ahead ("через 40 метров", "затем").
  final Set<int> _preAnnounced = {};

  /// Steps named after another one with "затем": at [maneuverRadius] they
  /// would be said right after it, so they wait until the user is there.
  final Set<int> _chained = {};

  /// Steps this close are said in one phrase.
  static const _chainMeters = 15.0, _chainLength = 3;

  /// Where a chained step is said again by itself.
  static const _chainedRadius = 5.0;

  /// Closer than this to the main phrase, "через 20 метров" only repeats it.
  static const _preAnnounceGap = 5.0;

  /// A step further back than this is said as passed: a bare "поворот
  /// направо" would send the user round the corner a second time.
  static const _passedMeters = 8.0;
  int _offRouteFixes = 0;
  bool _finished = false;
  bool get finished => _finished;

  /// First phrase when guidance begins.
  String get introduction {
    final first = route.steps.firstOrNull;
    final start = first != null && first.spoken ? ' ${first.instruction}.' : '';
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
    // just now is said as passed: the user may need to turn back to it.
    while (_next < route.steps.length &&
        _stepAlong[_next] < _progress - preAnnounceRadius) {
      _next++;
    }
    if (_next >= route.steps.length) return const GuideUpdate(GuideEvent.none);
    final index = _next, step = route.steps[index];
    final toStep = _stepAlong[index] - _progress;
    final radius = _chained.contains(index) ? _chainedRadius : maneuverRadius;
    if (toStep <= radius) {
      _next++;
      if (step.spoken) {
        if (toStep < -_passedMeters) {
          return GuideUpdate(
            GuideEvent.instruction,
            'Вы прошли: ${_lower(step.instruction)}.',
          );
        }
        final text = _withNext(index);
        // The user is already at the chained ones too: not again in a second.
        while (_chained.contains(_next) &&
            _stepAlong[_next] - _progress <= _chainedRadius) {
          _next++;
        }
        return GuideUpdate(
          GuideEvent.instruction,
          toStep > _passedMeters
              ? 'Примерно через 10 метров: $text.'
              : '${_upper(text)}.',
        );
      }
    } else if (toStep <= preAnnounceRadius &&
        toStep > maneuverRadius + _preAnnounceGap &&
        step.spoken &&
        _progress >= _stepAlong[index - 1] &&
        _preAnnounced.add(index)) {
      return GuideUpdate(
        GuideEvent.instruction,
        'Через ${spokenDistance(toStep)}: ${_withNext(index)}.',
      );
    }
    return const GuideUpdate(GuideEvent.none);
  }

  /// The step and those right after it: "поворот налево, затем переход через
  /// дорогу".
  String _withNext(int index) {
    final text = StringBuffer(_lower(route.steps[index].instruction));
    for (var i = index + 1; i < route.steps.length; i++) {
      if (i - index >= _chainLength ||
          !route.steps[i].spoken ||
          _stepAlong[i] - _stepAlong[i - 1] > _chainMeters) {
        break;
      }
      text.write(', затем ${_lower(route.steps[i].instruction)}');
      _preAnnounced.add(i);
      _chained.add(i);
    }
    return '$text';
  }

  static String _lower(String text) => text.isEmpty
      ? text
      : text.substring(0, 1).toLowerCase() + text.substring(1);
  static String _upper(String text) => text.isEmpty
      ? text
      : text.substring(0, 1).toUpperCase() + text.substring(1);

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
      expected: _progress,
    );
    if (near != null && near.distance <= offRouteMeters + _slack(fix)) {
      return near.along;
    }
    return projectOntoPolyline(here, route.path, _cumulative)?.along ??
        _progress;
  }
}
