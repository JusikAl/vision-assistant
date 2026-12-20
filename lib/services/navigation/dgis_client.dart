import 'dart:convert';

import 'package:http/http.dart' as http;

import '../cloud_access.dart';
import 'dgis_access.dart';
import 'geo.dart';
import 'place_category.dart';
import 'route_turns.dart';

/// 2GIS Places API 3.0 and Routing API 7.0.0: directly when the user saved
/// their own 2GIS key ([DgisAccess]), otherwise through the project website
/// (web/mobile_api/dgis.py), which holds a 2GIS key. Both send the same request
/// to 2GIS, and the website keeps its JSON shape, so parsing here matches the
/// 2GIS docs either way:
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
    this.pathIndex,
  });

  /// Where the maneuver happens (start of its outgoing path).
  final LatLng location;

  /// Index of [location] in [WalkingRoute.path], so guidance can tell how
  /// far along the route the maneuver is (not just how far in a line).
  final int? pathIndex;

  /// 2GIS `comment`, e.g. "Поворот направо на ул. Абая", or what
  /// [stepsFromLine] read from the route line.
  final String instruction;

  /// False for the service words "start" and "finish".
  bool get spoken {
    final text = instruction.trim().toLowerCase();
    return text.isNotEmpty && text != 'start' && text != 'finish';
  }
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
  Future<List<Place>> nearest(PlaceQuery place, LatLng from);
}

abstract interface class WalkingRouter {
  Future<WalkingRoute> route(LatLng from, LatLng to);
}

class DgisClient implements PlaceSearch, WalkingRouter {
  DgisClient({
    http.Client? client,
    CloudAccess? access,
    DgisAccess? dgis,
    this.config = const DgisConfig(),
  }) : _http = client ?? http.Client(),
       _access = access ?? CloudAccess.instance,
       _dgis = dgis ?? DgisAccess.instance;
  final http.Client _http;
  final CloudAccess _access;
  final DgisAccess _dgis;
  final DgisConfig config;

  /// The website waits up to 10 s for 2GIS.
  static const _timeout = Duration(seconds: 15);

  /// Same limit as MAX_ROUTE_METERS in web/mobile_api/dgis.py.
  static const _maxRouteMeters = 20000;
  static const _tooFar = 'Это место слишком далеко для пешеходного маршрута.';
  static const _keyRejected =
      'Ключ 2ГИС не принят или его лимит закончился. '
      'Проверьте «Облачные функции».';

  /// True when the phone asks 2GIS itself. The user's own key wins: it works
  /// without the website.
  Future<bool> _direct() async {
    await Future.wait([_dgis.load(), _access.load()]);
    if (_dgis.configured) return true;
    if (_access.configured) return false;
    throw const NavigationException(
      'Поиск мест не настроен: введите ключ 2ГИС в «Облачных функциях».',
    );
  }

  /// The answer and its JSON object, or null when the body is something else.
  Future<(int, Map<String, dynamic>?)> _send(
    Future<http.Response> Function() request,
  ) async {
    final http.Response response;
    try {
      response = await request().timeout(_timeout);
    } catch (_) {
      // The error text can hold the URL with the 2GIS key: it is dropped.
      throw const NavigationException(
        'Нет связи с сервисом карт. Проверьте интернет.',
      );
    }
    try {
      final decoded = jsonDecode(utf8.decode(response.bodyBytes));
      if (decoded is Map<String, dynamic>) {
        return (response.statusCode, decoded);
      }
    } catch (_) {}
    return (response.statusCode, null);
  }

  /// A request straight to 2GIS with the user's key.
  Future<Map<String, dynamic>> _askDgis(
    Future<http.Response> Function() request,
  ) async {
    final (status, data) = await _send(request);
    // Places answers HTTP 200 and puts the real code into meta.code.
    final code = switch (data) {
      {'meta': {'code': final int code}} when status == 200 => code,
      _ => status,
    };
    switch (code) {
      case 401 || 403:
        throw const NavigationException(_keyRejected);
      case 429:
        throw const NavigationException(
          'Слишком много запросов к картам. Попробуйте через минуту.',
        );
    }
    if (status == 204) return const {}; // Routing: no route, no body.
    if (status != 200) {
      throw const NavigationException('Сервис карт временно недоступен.');
    }
    return data ?? (throw const NavigationException(_unreadable));
  }

  static const _unreadable = 'Сервис карт вернул непонятный ответ.';

  Future<Map<String, dynamic>> _askWebsite(
    String path,
    Map<String, Object?> body,
  ) async {
    final (status, data) = await _send(
      () => _http.post(
        _access.endpoint(path),
        headers: {
          ..._access.headers,
          'Content-Type': 'application/json; charset=utf-8',
        },
        body: jsonEncode(body),
      ),
    );
    if (status != 200) {
      throw NavigationException(switch ((status, data?['error'])) {
        (401, _) => 'Ключ устройства не принят. Проверьте «Облачные функции».',
        (403, _) => 'Карты не разрешены для этого аккаунта.',
        (429, _) => 'Слишком много запросов к картам. Попробуйте через минуту.',
        (400, 'too_far') => _tooFar,
        (503, 'not_configured' || 'server_key_rejected') =>
          'Сервис карт на сервере не настроен.',
        _ => 'Сервис карт временно недоступен.',
      });
    }
    // The website passes on the code 2GIS puts into an HTTP 200 answer.
    if (data case {'meta': {'code': 401 || 403}}) {
      throw const NavigationException('Сервис карт на сервере не настроен.');
    }
    return data ?? (throw const NavigationException(_unreadable));
  }

  /// The request that web/mobile_api/dgis.py builds in places().
  Uri _placesUri(PlaceQuery place, LatLng from) {
    final point = '${from.lon},${from.lat}';
    return Uri.https('catalog.api.2gis.com', '/3.0/items', {
      'q': place.query,
      'location': point,
      'point': point,
      'radius': '${config.searchRadiusMeters}',
      'sort': 'distance',
      'fields': 'items.point,items.address',
      'page_size': '5',
      'locale': 'ru_KZ',
      'key': _dgis.key,
    });
  }

  @override
  Future<List<Place>> nearest(PlaceQuery place, LatLng from) async {
    final body = await _direct()
        ? await _askDgis(() => _http.get(_placesUri(place, from)))
        : await _askWebsite('places/', {
            'q': place.query,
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
          name: name.isEmpty ? place.spoken : name,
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
    if (!await _direct()) {
      return parseRoute(
        await _askWebsite('route/', {
          'from': {'lat': from.lat, 'lon': from.lon},
          'to': {'lat': to.lat, 'lon': to.lon},
        }),
      );
    }
    if (distanceMeters(from, to) > _maxRouteMeters) {
      throw const NavigationException(_tooFar);
    }
    // The request that web/mobile_api/dgis.py builds in route().
    return parseRoute(
      await _askDgis(
        () => _http.post(
          Uri.https('routing.api.2gis.com', '/routing/7.0.0/global', {
            'key': _dgis.key,
          }),
          headers: const {'Content-Type': 'application/json; charset=utf-8'},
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
            'transport': 'walking',
            'output': 'detailed',
            'locale': 'ru',
          }),
        ),
      ),
    );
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
    final sections = <PathSection>[];
    void addLine(Object? geometry) {
      final selection = geometry is Map ? geometry['selection'] : null;
      if (selection is! String) return;
      final start = path.length;
      path.addAll(parseLineString(selection));
      final style = (geometry as Map)['style'];
      if (style is String && path.length > start) {
        sections.add(PathSection(style, start, path.length - 1));
      }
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
        ),
      );
    }
    addLine((first['end_pedestrian_path'] as Map?)?['geometry']);
    if (path.length < 2) {
      throw const NavigationException('Пешеходный маршрут не найден.');
    }
    // Step 0 is the departure; turns sent by 2GIS itself are kept as they are.
    if (steps.isNotEmpty && !steps.skip(1).any((step) => step.spoken)) {
      steps.insertAll(1, stepsFromLine(path, sections));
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
