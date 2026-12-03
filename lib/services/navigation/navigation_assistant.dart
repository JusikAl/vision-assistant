import 'dart:async';

import 'compass.dart';
import 'dgis_client.dart';
import 'geo.dart';
import 'location_source.dart';
import 'place_category.dart';
import 'route_guide.dart';

/// Voice-facing navigation actions used by VoiceCommandHandler.
abstract interface class NavigationActions {
  Future<String> findNearest(PlaceCategory category);
  Future<String> startRoute();
  Future<String> stopRoute();
}

/// "Найди ближайший Магнум" → "веди" → spoken turn-by-turn guidance.
/// Every reply is a short Russian sentence for TTS. Guidance is a hint only:
/// it never replaces the cane, and safety warnings keep audio priority.
class NavigationAssistant implements NavigationActions {
  NavigationAssistant({
    required this.speak,
    PlaceSearch? search,
    WalkingRouter? router,
    LocationSource? location,
    CompassSource? compass,
    this.rerouteInterval = const Duration(seconds: 30),
    DateTime Function()? clock,
  }) : _search = search ?? _defaultClient,
       _router = router ?? _defaultClient,
       _location = location ?? GeolocatorLocationSource(),
       _compass = compass ?? NativeCompass(),
       _clock = clock ?? DateTime.now;

  static final DgisClient _defaultClient = DgisClient();

  final Future<void> Function(String text) speak;
  final PlaceSearch _search;
  final WalkingRouter _router;
  final LocationSource _location;
  final CompassSource _compass;
  final Duration rerouteInterval;
  final DateTime Function() _clock;

  PlaceCategory? _category;
  Place? _target;
  RouteGuide? _guide;
  StreamSubscription<LocationFix>? _subscription;
  DateTime? _lastReroute;
  bool _rerouting = false;
  bool _safetyNoticeGiven = false;

  bool get guiding => _guide != null && !_guide!.finished;
  Place? get target => _target;

  @override
  Future<String> findNearest(PlaceCategory category) async {
    unawaited(speak('Ищу, подождите.'));
    _compass.start();
    try {
      final fix = (await _location.current()).withCompass(
        await _freshHeading(),
      );
      final places = await _search.nearest(category, fix.position);
      if (places.isEmpty) {
        return 'Поблизости не найдено: ${category.nominative}.';
      }
      final place = places.first;
      _category = category;
      _target = place;
      final heading = fix.bestHeading;
      final direction = heading == null
          ? ''
          : ', ${relativeDirection(heading, bearingDegrees(fix.position, place.location))}';
      final address = place.address.isEmpty ? '' : ' Адрес: ${place.address}.';
      final hint = heading == null
          ? ' Чтобы узнать направление, держите телефон камерой вперёд.'
          : '';
      return '${category.nearest} в ${_prepositional(place.distance)} по прямой$direction.$address$hint '
          'Скажите «веди», чтобы построить маршрут.';
    } on NavigationException catch (e) {
      return e.spokenMessage;
    } finally {
      if (!guiding) _compass.stop();
    }
  }

  /// The sensor needs a moment after start; GPS may answer from cache at once.
  Future<double?> _freshHeading() async {
    for (var i = 0; i < 6 && _compass.heading == null; i++) {
      await Future<void>.delayed(const Duration(milliseconds: 100));
    }
    return _compass.heading;
  }

  /// Where to start walking: direction to the route point ~15 m ahead.
  String _startDirection(LocationFix fix, WalkingRoute route, LatLng target) {
    final heading = fix.bestHeading;
    if (heading == null) return '';
    final ahead = route.path.firstWhere(
      (p) => distanceMeters(fix.position, p) > 15,
      orElse: () => target,
    );
    final direction = relativeDirection(
      heading,
      bearingDegrees(fix.position, ahead),
    );
    return ' Направление движения: $direction.';
  }

  @override
  Future<String> startRoute() async {
    final target = _target;
    if (target == null) {
      return 'Сначала найдите место, например скажите: найди ближайший Магнум.';
    }
    _compass.start();
    try {
      final fix = (await _location.current()).withCompass(
        await _freshHeading(),
      );
      final route = await _router.route(fix.position, target.location);
      await _cancelSubscription();
      _guide = RouteGuide(
        route: route,
        destination: target.location,
        destinationName: _category?.nominative ?? target.name,
      );
      _subscription = _location.fixes().listen(
        _onFix,
        onError: (Object _) =>
            unawaited(speak('Сигнал GPS потерян. Ведение приостановлено.')),
      );
      final notice = _safetyNoticeGiven
          ? ''
          : ' Маршрут — только подсказка. Ориентируйтесь тростью и будьте внимательны на переходах.';
      _safetyNoticeGiven = true;
      final start = _startDirection(fix, route, target.location);
      return '${_guide!.introduction}$start$notice';
    } on NavigationException catch (e) {
      if (!guiding) _compass.stop();
      return e.spokenMessage;
    }
  }

  @override
  Future<String> stopRoute() async {
    final wasGuiding = guiding;
    await _cancelSubscription();
    _guide = null;
    _compass.stop();
    return wasGuiding ? 'Маршрут отменён.' : 'Маршрут не был запущен.';
  }

  Future<void> _onFix(LocationFix fix) async {
    final guide = _guide;
    if (guide == null) return;
    final update = guide.onFix(fix.withCompass(_compass.heading));
    switch (update.event) {
      case GuideEvent.none:
        return;
      case GuideEvent.instruction:
        await speak(update.message);
      case GuideEvent.arrived:
        await _cancelSubscription();
        _compass.stop();
        await speak(update.message);
      case GuideEvent.offRoute:
        await _reroute(fix);
    }
  }

  Future<void> _reroute(LocationFix fix) async {
    final target = _target, now = _clock();
    if (target == null || _rerouting) return;
    if (_lastReroute != null &&
        now.difference(_lastReroute!) < rerouteInterval) {
      return;
    }
    _rerouting = true;
    _lastReroute = now;
    try {
      await speak('Вы отошли от маршрута. Перестраиваю.');
      final route = await _router.route(fix.position, target.location);
      if (_guide == null) return; // Cancelled meanwhile.
      _guide = RouteGuide(
        route: route,
        destination: target.location,
        destinationName: _category?.nominative ?? target.name,
      );
      await speak(_guide!.introduction);
    } on NavigationException catch (e) {
      await speak(e.spokenMessage);
    } finally {
      _rerouting = false;
    }
  }

  Future<void> _cancelSubscription() async {
    final subscription = _subscription;
    _subscription = null;
    await subscription?.cancel();
  }

  Future<void> dispose() {
    _compass.stop();
    return _cancelSubscription();
  }

  /// "в 350 метрах", "в 1,2 километра".
  static String _prepositional(double meters) {
    final spoken = spokenDistance(meters);
    return spoken
        .replaceFirst(RegExp(r'метр(а|ов)?$'), 'метрах')
        .replaceFirst(RegExp(r'километр(ов)?$'), 'километрах');
  }
}
