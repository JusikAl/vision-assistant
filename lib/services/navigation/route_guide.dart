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
  });

  final WalkingRoute route;
  final LatLng destination;
  final String destinationName;
  final double maneuverRadius,
      preAnnounceRadius,
      offRouteMeters,
      arrivalRadius,
      maxAccuracy;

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

    // Skip maneuvers the user has already passed (closer to a later one).
    while (_next + 1 < route.steps.length &&
        distanceMeters(here, route.steps[_next + 1].location) <
            distanceMeters(here, route.steps[_next].location) &&
        distanceMeters(here, route.steps[_next].location) > preAnnounceRadius) {
      _next++;
    }
    if (_next >= route.steps.length) return const GuideUpdate(GuideEvent.none);
    final step = route.steps[_next];
    final toStep = distanceMeters(here, step.location);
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

  static bool _usable(String instruction) {
    final text = instruction.trim().toLowerCase();
    return text.isNotEmpty && text != 'start' && text != 'finish';
  }
}
