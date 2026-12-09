import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:geolocator/geolocator.dart';

import 'dgis_client.dart';
import 'geo.dart';
import 'route_guide.dart';

abstract interface class LocationSource {
  /// One fresh fix; throws [NavigationException] with a speakable reason.
  Future<LocationFix> current();

  /// Continuous fixes while guiding.
  Stream<LocationFix> fixes();
}

/// Foreground-only GPS through the geolocator plugin.
class GeolocatorLocationSource implements LocationSource {
  /// Route guidance: a new fix after every 3 m of movement.
  GeolocatorLocationSource()
    : settings = const LocationSettings(
        accuracy: LocationAccuracy.best,
        distanceFilter: 3,
      );

  /// A fix every [interval] whether the user moves or not. For the geo
  /// zones: GeoZoneService treats a fix older than `max_fix_age_s` (10 s) as
  /// stale, so a distance filter would drop the zone exactly while the user
  /// stands at a crossing. On Android geolocator otherwise asks for a fix
  /// every 5 s at most.
  GeolocatorLocationSource.continuous({
    Duration interval = const Duration(seconds: 1),
    TargetPlatform? platform,
  }) : settings = (platform ?? defaultTargetPlatform) == TargetPlatform.android
           ? AndroidSettings(
               accuracy: LocationAccuracy.best,
               distanceFilter: 0,
               intervalDuration: interval,
             )
           : const LocationSettings(
               accuracy: LocationAccuracy.best,
               distanceFilter: 0,
             );

  @visibleForTesting
  final LocationSettings settings;

  Future<void> _ensureAccess() async {
    if (!await Geolocator.isLocationServiceEnabled()) {
      throw const NavigationException(
        'Геолокация выключена. Включите её в настройках телефона.',
      );
    }
    var permission = await Geolocator.checkPermission();
    if (permission == LocationPermission.denied) {
      permission = await Geolocator.requestPermission();
    }
    if (permission == LocationPermission.denied ||
        permission == LocationPermission.deniedForever ||
        permission == LocationPermission.unableToDetermine) {
      throw const NavigationException(
        'Нет доступа к местоположению. Разрешите его в настройках приложения.',
      );
    }
  }

  static LocationFix _fix(Position p) => LocationFix(
    LatLng(p.latitude, p.longitude),
    accuracy: p.accuracy,
    heading: p.heading,
    speed: p.speed,
  );

  @override
  Future<LocationFix> current() async {
    await _ensureAccess();
    try {
      final position = await Geolocator.getCurrentPosition(
        locationSettings: settings,
      ).timeout(const Duration(seconds: 15));
      return _fix(position);
    } catch (_) {
      throw const NavigationException(
        'Не удалось определить местоположение. Попробуйте на открытом месте.',
      );
    }
  }

  @override
  Stream<LocationFix> fixes() =>
      Geolocator.getPositionStream(locationSettings: settings).map(_fix);
}
