import 'dart:async';

import 'package:flutter/foundation.dart';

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
    Future<double?> Function(LatLng where)? declination,
    this.onGuidingChanged,
    this.rerouteInterval = const Duration(seconds: 30),
    this.gpsRetryDelay = const Duration(seconds: 5),
    DateTime Function()? clock,
  }) : _search = search ?? _defaultClient,
       _router = router ?? _defaultClient,
       _location = location ?? GeolocatorLocationSource(),
       _compass = compass ?? NativeCompass(),
       _declination = declination ?? magneticDeclination,
       _clock = clock ?? DateTime.now;

  static final DgisClient _defaultClient = DgisClient();

  final Future<void> Function(String text) speak;
  final PlaceSearch _search;
  final WalkingRouter _router;
  final LocationSource _location;
  final CompassSource _compass;

  /// Degrees east of true north the compass reads at a place: bearings to
  /// places are true, the compass is magnetic.
  final Future<double?> Function(LatLng where) _declination;

  /// Called when guidance starts or ends (the screen stays on meanwhile).
  final void Function(bool guiding)? onGuidingChanged;
  final Duration rerouteInterval;

  /// A GPS stream that ended is opened again after this delay.
  final Duration gpsRetryDelay;
  final DateTime Function() _clock;

  PlaceCategory? _category;
  Place? _target;
  RouteGuide? _guide;
  StreamSubscription<LocationFix>? _subscription;
  DateTime? _lastReroute;
  bool _rerouting = false;
  bool _safetyNoticeGiven = false;
  double _declinationDegrees = 0;
  LocationFix? _lastFix;
  bool _gpsLost = false;
  Timer? _gpsRetry;
  Timer? _deferredReroute;
  bool _wasGuiding = false;

  bool get guiding => _guide != null && !_guide!.finished;
  Place? get target => _target;

  @override
  Future<String> findNearest(PlaceCategory category) async {
    unawaited(speak('Ищу, подождите.'));
    _compass.start();
    try {
      final fix = await _withCompass(await _location.current());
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
      return '${category.nearest} в ${prepositional(place.distance)} по прямой$direction.$address$hint '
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

  /// [fix] with the true-north compass heading; refreshes the declination
  /// for this place.
  Future<LocationFix> _withCompass(LocationFix fix) async {
    final magnetic = await _freshHeading();
    try {
      final declination = await _declination(fix.position);
      if (declination != null && declination.isFinite) {
        _declinationDegrees = declination;
      }
    } catch (_) {
      // Keep the last value: a few degrees off is better than no direction.
    }
    return fix.withCompass(_trueHeading(magnetic));
  }

  double? _trueHeading(double? magnetic) =>
      magnetic == null ? null : (magnetic + _declinationDegrees) % 360;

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
      final fix = await _withCompass(await _location.current());
      final route = await _router.route(fix.position, target.location);
      await _cancelSubscription();
      _guide = RouteGuide(
        route: route,
        destination: target.location,
        destinationName: _category?.nominative ?? target.name,
      );
      _listen();
      _notifyGuiding();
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
    _notifyGuiding();
    return wasGuiding ? 'Маршрут отменён.' : 'Маршрут не был запущен.';
  }

  void _notifyGuiding() {
    final now = guiding;
    if (now == _wasGuiding) return;
    _wasGuiding = now;
    onGuidingChanged?.call(now);
  }

  /// GPS fixes while guiding. A lost signal is said once and so is its
  /// return; a stream that ended is opened again.
  void _listen() {
    _gpsRetry?.cancel();
    final subscription = _location.fixes().listen(
      (fix) {
        if (_gpsLost) {
          _gpsLost = false;
          if (guiding) {
            unawaited(speak('Сигнал GPS восстановлен. Продолжаю ведение.'));
          }
        }
        unawaited(_onFix(fix));
      },
      onError: (Object _) => _signalLost(),
      onDone: () {
        _subscription = null;
        _signalLost();
        if (!guiding) return;
        _gpsRetry?.cancel();
        _gpsRetry = Timer(gpsRetryDelay, () {
          if (guiding && _subscription == null) _listen();
        });
      },
    );
    _subscription = subscription;
  }

  void _signalLost() {
    if (!guiding || _gpsLost) return;
    _gpsLost = true;
    unawaited(speak('Сигнал GPS потерян. Ведение приостановлено.'));
  }

  Future<void> _onFix(LocationFix fix) async {
    final guide = _guide;
    if (guide == null) return;
    final located = fix.withCompass(_trueHeading(_compass.heading));
    _lastFix = located;
    final update = guide.onFix(located);
    switch (update.event) {
      case GuideEvent.none:
        return;
      case GuideEvent.instruction:
        await speak(update.message);
      case GuideEvent.arrived:
        await _cancelSubscription();
        _compass.stop();
        _notifyGuiding();
        await speak(update.message);
      case GuideEvent.offRoute:
        await _reroute(located);
    }
  }

  Future<void> _reroute(LocationFix fix) async {
    final target = _target, now = _clock();
    if (target == null || _rerouting) return;
    final last = _lastReroute;
    if (last != null && now.difference(last) < rerouteInterval) {
      // Too soon to ask 2GIS again, but the user must not walk on with the
      // old instructions in silence: say so now, rebuild when allowed.
      if (_deferredReroute == null) {
        unawaited(
          speak(
            'Вы снова отошли от маршрута. Перестрою через несколько секунд.',
          ),
        );
        _deferredReroute = Timer(rerouteInterval - now.difference(last), () {
          _deferredReroute = null;
          final latest = _lastFix ?? fix;
          final guide = _guide;
          if (guide != null && guiding && !guide.isOnRoute(latest)) {
            unawaited(_reroute(latest));
          }
        });
      }
      return;
    }
    _deferredReroute?.cancel();
    _deferredReroute = null;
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
    _gpsRetry?.cancel();
    _gpsRetry = null;
    _deferredReroute?.cancel();
    _deferredReroute = null;
    _gpsLost = false;
    final subscription = _subscription;
    _subscription = null;
    await subscription?.cancel();
  }

  Future<void> dispose() {
    _compass.stop();
    final done = _cancelSubscription();
    _guide = null;
    _notifyGuiding();
    return done;
  }

  /// "в 350 метрах", "в 1 километре", "в 2 километрах"; after a fraction
  /// the genitive stays: "в 1,2 километра".
  @visibleForTesting
  static String prepositional(double meters) {
    final spoken = spokenDistance(meters);
    final match = RegExp(r'^(\d+) (метр|километр)(?:а|ов)?$')
        .firstMatch(spoken);
    if (match == null) return spoken;
    final n = int.parse(match[1]!);
    final ending = n % 10 == 1 && n % 100 != 11 ? 'е' : 'ах';
    return '$n ${match[2]}$ending';
  }
}
