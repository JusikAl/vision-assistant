import 'dart:convert';

import 'package:http/http.dart' as http;

import '../cloud_access.dart';

import 'geo.dart';
import 'place_category.dart';

/// 2GIS Places API 3.0 and Routing API 7.0.0 through the project website
/// (web/mobile_api/dgis.py), which holds the 2GIS key. The replies keep the
/// 2GIS JSON shape, so parsing here matches the 2GIS docs:
///   https://docs.2gis.com/en/api/search/places/overview
///   https://docs.2gis.com/en/api/navigation/routing/overview
class DgisConfig {
  const DgisConfig({this.searchRadiusMeters = 3000});
  final int searchRadiusMeters;
}

class NavigationException implements Exception {
  const NavigationException(this.spokenMessage);

  /// Russian text safe to speak to the user.
  final String spokenMessage;
  @override
  String toString() => 'NavigationException: $spokenMessage';
}

class Place {
  const Place({
    required this.name,
    required this.address,
    required this.location,
    required this.distance,
  });
  final String name, address;
  final LatLng location;

  /// Straight-line distance from the search position, meters (computed here).
  final double distance;
}

class RouteStep {
  const RouteStep({
    required this.location,
    required this.instruction,
    required this.distanceAfter,
    this.pathIndex,
  });

  /// Where the maneuver happens (start of its outgoing path).
  final LatLng location;

  /// Index of [location] in [WalkingRoute.path], so guidance can tell how
  /// far along the route the maneuver is (not just how far in a line).
  final int? pathIndex;

  /// 2GIS `comment`, e.g. "Поворот направо на ул. Абая".
  final String instruction;
  final double distanceAfter;
}

class WalkingRoute {
  const WalkingRoute({
    required this.steps,
    required this.path,
    required this.totalDistance,
  });
  final List<RouteStep> steps;
  final List<LatLng> path;
  final double totalDistance;
}

abstract interface class PlaceSearch {
  Future<List<Place>> nearest(PlaceCategory category, LatLng from);
}

abstract interface class WalkingRouter {
  Future<WalkingRoute> route(LatLng from, LatLng to);
}

class DgisClient implements PlaceSearch, WalkingRouter {
  DgisClient({
    http.Client? client,
    CloudAccess? access,
    this.config = const DgisConfig(),
  }) : _http = client ?? http.Client(),
       _access = access ?? CloudAccess.instance;
  final http.Client _http;
  final CloudAccess _access;
  final DgisConfig config;

  /// The website waits up to 10 s for 2GIS.
  static const _timeout = Duration(seconds: 15);

  Future<Map<String, dynamic>> _post(
    String path,
    Map<String, Object?> body,
  ) async {
    await _access.load();
    if (!_access.configured) {
      throw NavigationException(
        _access.available
            ? 'Поиск мест недоступен: введите ключ устройства в «Облачных функциях».'
            : 'Поиск мест не настроен в этой сборке.',
      );
    }
    final http.Response response;
    try {
      response = await _http
          .post(
            _access.endpoint(path),
            headers: {
              ..._access.headers,
              'Content-Type': 'application/json; charset=utf-8',
            },
            body: jsonEncode(body),
          )
          .timeout(_timeout);
    } catch (_) {
      throw const NavigationException(
        'Нет связи с сервисом карт. Проверьте интернет.',
      );
    }
    Map<String, dynamic>? data;
    try {
      final decoded = jsonDecode(utf8.decode(response.bodyBytes));
      if (decoded is Map<String, dynamic>) data = decoded;
    } catch (_) {}
    if (response.statusCode != 200) {
      throw NavigationException(switch ((response.statusCode, data?['error'])) {
        (401, _) => 'Ключ устройства не принят. Проверьте «Облачные функции».',
        (403, _) => 'Карты не разрешены для этого аккаунта.',
        (429, _) => 'Слишком много запросов к картам. Попробуйте через минуту.',
        (400, 'too_far') =>
          'Это место слишком далеко для пешеходного маршрута.',
        (503, 'not_configured' || 'server_key_rejected') =>
          'Сервис карт на сервере не настроен.',
        _ => 'Сервис карт временно недоступен.',
      });
    }
    if (data == null) {
      throw const NavigationException('Сервис карт вернул непонятный ответ.');
    }
    return data;
  }

  @override
  Future<List<Place>> nearest(PlaceCategory category, LatLng from) async {
    final body = await _post('places/', {
      'q': category.query,
      'lat': from.lat,
      'lon': from.lon,
      'radius': config.searchRadiusMeters,
    });
    final code = (body['meta'] as Map?)?['code'];
    if (code == 404) return const []; // 2GIS: nothing found.
    if (code != 200) {
      throw const NavigationException('Сервис карт не смог выполнить поиск.');
    }
    final items = ((body['result'] as Map?)?['items'] as List?) ?? const [];
    final places = <Place>[];
    for (final raw in items.whereType<Map>()) {
      final point = raw['point'];
      if (point is! Map || point['lat'] is! num || point['lon'] is! num) {
        continue;
      }
      final location = LatLng(
        (point['lat'] as num).toDouble(),
        (point['lon'] as num).toDouble(),
      );
      final name = '${raw['name'] ?? ''}'.trim();
      places.add(
        Place(
          name: name.isEmpty ? category.nominative : name,
          address: '${raw['address_name'] ?? ''}'.trim(),
          location: location,
          distance: distanceMeters(from, location),
        ),
      );
    }
    places.sort((a, b) => a.distance.compareTo(b.distance));
    return places;
  }

  @override
  Future<WalkingRoute> route(LatLng from, LatLng to) async {
    final body = await _post('route/', {
      'from': {'lat': from.lat, 'lon': from.lon},
      'to': {'lat': to.lat, 'lon': to.lon},
    });
    return parseRoute(body);
  }

  /// Parses a 2GIS routing response. Accepts `maneuvers`/`geometry` as a list
  /// or as an index-keyed object (both shapes appear in the docs).
  static WalkingRoute parseRoute(Map<String, dynamic> body) {
    final results = body['result'];
    if (body['status'] != 'OK' || results is! List || results.isEmpty) {
      throw const NavigationException('Пешеходный маршрут не найден.');
    }
    final first = results.first as Map;
    final steps = <RouteStep>[];
    final path = <LatLng>[];
    void addLine(Object? geometry) {
      final selection = geometry is Map ? geometry['selection'] : null;
      if (selection is String) path.addAll(parseLineString(selection));
    }

    addLine((first['begin_pedestrian_path'] as Map?)?['geometry']);
    for (final raw in _values(first['maneuvers']).whereType<Map>()) {
      final outgoing = raw['outcoming_path'];
      final segments = outgoing is Map
          ? _values(outgoing['geometry'])
          : const [];
      final startIndex = path.length;
      for (final segment in segments) {
        addLine(segment);
      }
      final index = path.length > startIndex ? startIndex : path.length - 1;
      final comment = '${raw['comment'] ?? ''}'.trim();
      if (index < 0) continue;
      steps.add(
        RouteStep(
          location: path[index],
          pathIndex: index,
          instruction: comment,
          distanceAfter: outgoing is Map && outgoing['distance'] is num
              ? (outgoing['distance'] as num).toDouble()
              : 0,
        ),
      );
    }
    addLine((first['end_pedestrian_path'] as Map?)?['geometry']);
    if (path.length < 2) {
      throw const NavigationException('Пешеходный маршрут не найден.');
    }
    final total = first['total_distance'] is num
        ? (first['total_distance'] as num).toDouble()
        : _length(path);
    return WalkingRoute(steps: steps, path: path, totalDistance: total);
  }

  static Iterable<Object?> _values(Object? value) => switch (value) {
    List() => value,
    Map() =>
      (value.keys.toList()..sort(
            (a, b) =>
                (int.tryParse('$a') ?? 0).compareTo(int.tryParse('$b') ?? 0),
          ))
          .map((key) => value[key]),
    _ => const [],
  };

  static double _length(List<LatLng> path) {
    var sum = 0.0;
    for (var i = 0; i + 1 < path.length; i++) {
      sum += distanceMeters(path[i], path[i + 1]);
    }
    return sum;
  }

  void close() => _http.close();
}

/// "LINESTRING(lon lat[ z], lon lat[ z], ...)" → points.
List<LatLng> parseLineString(String wkt) {
  final open = wkt.indexOf('('), close = wkt.lastIndexOf(')');
  if (open < 0 || close <= open) return const [];
  final points = <LatLng>[];
  for (final pair in wkt.substring(open + 1, close).split(',')) {
    final parts = pair.trim().split(RegExp(r'\s+'));
    if (parts.length < 2) continue;
    final lon = double.tryParse(parts[0]), lat = double.tryParse(parts[1]);
    if (lon == null || lat == null) continue;
    points.add(LatLng(lat, lon));
  }
  return points;
}
