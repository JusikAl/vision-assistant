import 'dart:convert';

import 'package:http/http.dart' as http;

import 'geo.dart';
import 'place_category.dart';

/// 2GIS Places API 3.0 and Routing API 7.0.0.
/// Docs: https://docs.2gis.com/en/api/search/places/overview
///       https://docs.2gis.com/en/api/navigation/routing/overview
/// The key is passed at build time: --dart-define=DGIS_API_KEY=...
class DgisConfig {
  const DgisConfig({
    this.apiKey = const String.fromEnvironment('DGIS_API_KEY'),
    // The docs confirm point type "walking" for pedestrian routes; the
    // transport enum value for walking is not spelled out, so it is
    // configurable and must be checked against a live key.
    this.walkingTransport = const String.fromEnvironment(
      'DGIS_WALK_TRANSPORT',
      defaultValue: 'walking',
    ),
    this.searchRadiusMeters = 3000,
  });
  final String apiKey;
  final String walkingTransport;
  final int searchRadiusMeters;
  bool get configured => apiKey.trim().isNotEmpty;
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
  });

  /// Where the maneuver happens (start of its outgoing path).
  final LatLng location;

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
  DgisClient({http.Client? client, this.config = const DgisConfig()})
    : _http = client ?? http.Client();
  final http.Client _http;
  final DgisConfig config;
  static const _timeout = Duration(seconds: 10);

  void _requireKey() {
    if (!config.configured) {
      throw const NavigationException(
        'Поиск мест не настроен: нужен ключ 2GIS.',
      );
    }
  }

  Future<Map<String, dynamic>> _json(Future<http.Response> request) async {
    final http.Response response;
    try {
      response = await request.timeout(_timeout);
    } catch (_) {
      throw const NavigationException(
        'Нет связи с сервисом карт. Проверьте интернет.',
      );
    }
    if (response.statusCode == 404) {
      return {
        'meta': {'code': 404},
      }; // Nothing found.
    }
    if (response.statusCode != 200) {
      throw NavigationException(
        response.statusCode == 403 || response.statusCode == 401
            ? 'Ключ 2GIS не принят. Проверьте настройки.'
            : 'Сервис карт временно недоступен.',
      );
    }
    try {
      return jsonDecode(utf8.decode(response.bodyBytes))
          as Map<String, dynamic>;
    } catch (_) {
      throw const NavigationException('Сервис карт вернул непонятный ответ.');
    }
  }

  @override
  Future<List<Place>> nearest(PlaceCategory category, LatLng from) async {
    _requireKey();
    final uri = Uri.https('catalog.api.2gis.com', '/3.0/items', {
      'q': category.query,
      'location': '${from.lon},${from.lat}',
      'point': '${from.lon},${from.lat}',
      'radius': '${config.searchRadiusMeters}',
      'sort': 'distance',
      'fields': 'items.point,items.address',
      'page_size': '5',
      'locale': 'ru_KZ',
      'key': config.apiKey,
    });
    final body = await _json(_http.get(uri));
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
      places.add(
        Place(
          name: '${raw['name'] ?? category.nominative}',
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
    _requireKey();
    final uri = Uri.https('routing.api.2gis.com', '/routing/7.0.0/global', {
      'key': config.apiKey,
    });
    final body = await _json(
      _http.post(
        uri,
        headers: {'Content-Type': 'application/json; charset=utf-8'},
        body: jsonEncode({
          'points': [
            {
              'type': 'walking',
              'lon': from.lon,
              'lat': from.lat,
              'start': true,
            },
            {'type': 'walking', 'lon': to.lon, 'lat': to.lat},
          ],
          'transport': config.walkingTransport,
          'output': 'detailed',
          'locale': 'ru',
        }),
      ),
    );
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
      final location = path.length > startIndex
          ? path[startIndex]
          : (path.isNotEmpty ? path.last : null);
      final comment = '${raw['comment'] ?? ''}'.trim();
      if (location == null) continue;
      steps.add(
        RouteStep(
          location: location,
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
