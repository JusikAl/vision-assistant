import 'dart:async';
import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:navisense/services/cloud_access.dart';
import 'package:navisense/services/navigation/compass.dart';
import 'package:navisense/services/navigation/dgis_access.dart';
import 'package:navisense/services/navigation/dgis_client.dart';
import 'package:navisense/services/navigation/geo.dart';
import 'package:navisense/services/navigation/location_source.dart';
import 'package:navisense/services/navigation/navigation_assistant.dart';
import 'package:navisense/services/navigation/place_category.dart';
import 'package:navisense/services/navigation/route_guide.dart';
import 'package:navisense/services/voice_command_handler.dart';
import 'package:navisense/services/voice_command_parser.dart';
import 'package:navisense/services/voice_command_router.dart';

/// Almaty-like coordinates. 0.001° lat ≈ 111 m.
const home = LatLng(43.2380, 76.9450);
LatLng north(double meters, [LatLng from = home]) =>
    LatLng(from.lat + meters / 111195, from.lon);
LatLng east(double meters, [LatLng from = home]) => LatLng(
  from.lat,
  from.lon + meters / (111195 * 0.7288), // cos(43.238°)
);

const _deviceKey = 'navi_abcdefghijklmnopqrstuvwxyz012345';

/// Website access with a saved device key (or none).
Future<CloudAccess> cloud([String? key = _deviceKey]) async {
  final access = CloudAccess(
    baseUrl: 'https://navi.example/',
    store: MemoryCloudTokenStore(key),
  );
  await access.load();
  return access;
}

const _dgisKey = '01234567-89ab-cdef-0123-456789abcdef';

/// The user's own 2GIS key saved on the phone (or none).
DgisAccess dgis([String? key]) => DgisAccess(store: MemoryCloudTokenStore(key));

Matcher says(String text) => throwsA(
  isA<NavigationException>().having(
    (e) => e.spokenMessage,
    'message',
    contains(text),
  ),
);

String line(List<LatLng> points) =>
    'LINESTRING(${points.map((p) => '${p.lon} ${p.lat}').join(', ')})';

/// Route: 200 m north, then turn right, 100 m east.
final corner = north(200);
final goal = east(100, corner);
Map<String, dynamic> routeJson({bool keyedManeuvers = false}) {
  final maneuvers = [
    {
      'comment': 'Начало движения на север',
      'outcoming_path': {
        'distance': 200,
        'geometry': [
          {
            'selection': line([home, north(100), corner]),
          },
        ],
      },
    },
    {
      'comment': 'Поворот направо на ул. Абая',
      'outcoming_path': {
        'distance': 100,
        'geometry': [
          {
            'selection': line([corner, goal]),
          },
        ],
      },
    },
    {'comment': 'finish'},
  ];
  return {
    'status': 'OK',
    'result': [
      {
        'total_distance': 300,
        'maneuvers': keyedManeuvers
            ? {for (var i = 0; i < maneuvers.length; i++) '$i': maneuvers[i]}
            : maneuvers,
      },
    ],
  };
}

class FakeLocation implements LocationSource {
  LocationFix fix = const LocationFix(home);
  NavigationException? error;
  var controller = StreamController<LocationFix>.broadcast();
  int listens = 0;
  @override
  Future<LocationFix> current() async {
    if (error != null) throw error!;
    return fix;
  }

  @override
  Stream<LocationFix> fixes() {
    listens++;
    return controller.stream;
  }
}

class FakeCompass implements CompassSource {
  double? value;
  bool running = false;
  @override
  double? get heading => running ? value : null;
  @override
  void start() => running = true;
  @override
  void stop() => running = false;
}

class FakeMaps implements PlaceSearch, WalkingRouter {
  List<Place> places = [];
  int routes = 0;
  NavigationException? routeError;
  PlaceQuery? lastQuery;
  @override
  Future<List<Place>> nearest(PlaceQuery place, LatLng from) async {
    lastQuery = place;
    return places;
  }

  @override
  Future<WalkingRoute> route(LatLng from, LatLng to) async {
    routes++;
    if (routeError != null) throw routeError!;
    return DgisClient.parseRoute(routeJson());
  }
}

void main() {
  group('geo', () {
    test('distance, bearing and polyline distance', () {
      expect(distanceMeters(home, north(200)), closeTo(200, 1));
      expect(bearingDegrees(home, north(50)), closeTo(0, 1));
      expect(bearingDegrees(home, east(50)), closeTo(90, 1));
      expect(distanceToPolyline(east(30), [home, north(200)]), closeTo(30, 1));
      expect(
        distanceToPolyline(north(250), [home, north(200)]),
        closeTo(50, 1),
      );
    });

    test('relative direction from walking heading', () {
      expect(relativeDirection(0, 5), 'прямо впереди');
      expect(relativeDirection(0, 90), 'справа');
      expect(relativeDirection(0, 300), 'впереди слева');
      expect(relativeDirection(90, 270), 'позади вас');
    });

    test('spoken distance is rounded and declined', () {
      expect(spokenDistance(7), '10 метров');
      expect(spokenDistance(42), '40 метров');
      expect(spokenDistance(351), '350 метров');
      expect(spokenDistance(1240), '1,2 километра');
      expect(spokenDistance(2010), '2 километра');
      expect(spokenDistance(5000), '5 километров');
    });

    test('WKT LINESTRING with optional altitude', () {
      expect(
        parseLineString('LINESTRING(76.9 43.2 0, 76.91 43.21 5)')
            .map((p) => (p.lat, p.lon)),
        [(43.2, 76.9), (43.21, 76.91)],
      );
      expect(parseLineString('garbage'), isEmpty);
    });
  });

  group('2GIS client', () {
    test('places go through the website with the device key', () async {
      late http.Request seen;
      final client = DgisClient(
        dgis: dgis(),
        access: await cloud(),
        client: MockClient((request) async {
          seen = request;
          return http.Response.bytes(
            utf8.encode(
              jsonEncode({
                'meta': {'code': 200},
                'result': {
                  'items': [
                    {
                      'name': 'Magnum Cash&Carry',
                      'address_name': 'Абая, 12',
                      'point': {'lat': north(800).lat, 'lon': north(800).lon},
                    },
                    {'name': 'без координат'},
                    {
                      'name': 'Magnum',
                      'address_name': 'Сатпаева, 3',
                      'point': {'lon': east(300).lon, 'lat': east(300).lat},
                    },
                  ],
                },
              }),
            ),
            200,
          );
        }),
      );
      final places = await client.nearest(PlaceCategory.magnum, home);
      expect(seen.method, 'POST');
      expect(seen.url.toString(), 'https://navi.example/api/mobile/v1/places/');
      expect(seen.headers['Authorization'], 'Bearer $_deviceKey');
      expect(seen.url.queryParameters, isEmpty, reason: 'no key in the URL');
      final sent = jsonDecode(seen.body) as Map<String, dynamic>;
      expect(sent, {
        'q': 'Magnum',
        'lat': home.lat,
        'lon': home.lon,
        'radius': 3000,
      });
      expect(places.map((p) => p.address), ['Сатпаева, 3', 'Абая, 12']);
      expect(places.first.distance, closeTo(300, 2));
    });

    test(
      'nothing found, missing key and server errors are speakable',
      () async {
        var calls = 0;
        Future<List<Place>> search(
          http.Response response, [
          String? key = _deviceKey,
        ]) async => DgisClient(
          dgis: dgis(),
          access: await cloud(key),
          client: MockClient((_) async {
            calls++;
            return response;
          }),
        ).nearest(PlaceCategory.pharmacy, home);
        expect(
          await search(
            http.Response('{"meta":{"code":404},"result":null}', 200),
          ),
          isEmpty,
        );
        calls = 0;
        await expectLater(
          search(http.Response('', 200), null),
          says('введите ключ 2ГИС'),
        );
        expect(calls, 0, reason: 'nothing is sent without any key');
        await expectLater(
          search(http.Response('{"error":"invalid_token"}', 401)),
          says('Ключ устройства не принят'),
        );
        await expectLater(
          search(http.Response('{"error":"rate_limited"}', 429)),
          says('через минуту'),
        );
        await expectLater(
          search(http.Response('{"error":"not_configured"}', 503)),
          says('не настроен'),
        );
        // 2GIS refuses the website's key inside an HTTP 200 answer.
        await expectLater(
          search(http.Response('{"meta":{"code":403},"result":{}}', 200)),
          says('на сервере не настроен'),
        );
      },
    );

    test('routing goes through the website and parses both shapes', () async {
      late Map<String, dynamic> body;
      late Uri seen;
      final client = DgisClient(
        dgis: dgis(),
        access: await cloud(),
        client: MockClient((request) async {
          seen = request.url;
          body = jsonDecode(request.body) as Map<String, dynamic>;
          return http.Response.bytes(utf8.encode(jsonEncode(routeJson())), 200);
        }),
      );
      final route = await client.route(home, goal);
      expect(seen.path, '/api/mobile/v1/route/');
      expect(body, {
        'from': {'lat': home.lat, 'lon': home.lon},
        'to': {'lat': goal.lat, 'lon': goal.lon},
      });
      expect(route.totalDistance, 300);
      expect(route.steps[1].instruction, 'Поворот направо на ул. Абая');
      expect(distanceMeters(route.steps[1].location, corner), lessThan(1));
      final keyed = DgisClient.parseRoute(routeJson(keyedManeuvers: true));
      expect(keyed.steps.map((s) => s.instruction), [
        for (final s in route.steps) s.instruction,
      ]);
      expect(
        () => DgisClient.parseRoute({'status': 'ROUTE_NOT_FOUND'}),
        throwsA(isA<NavigationException>()),
      );
    });

    test('with the own key the phone asks 2GIS itself, not the site', () async {
      final seen = <http.Request>[];
      final client = DgisClient(
        dgis: dgis(_dgisKey),
        access: await cloud(),
        client: MockClient((request) async {
          seen.add(request);
          return http.Response.bytes(
            utf8.encode(
              jsonEncode(
                request.method == 'POST'
                    ? routeJson()
                    : {
                        'meta': {'code': 200},
                        'result': {
                          'items': [
                            {
                              'name': 'Аптека «Европа»',
                              'address_name': 'Абая, 12',
                              'point': {'lat': goal.lat, 'lon': goal.lon},
                            },
                          ],
                        },
                      },
              ),
            ),
            200,
          );
        }),
      );
      final places = await client.nearest(PlaceCategory.pharmacy, home);
      expect(places.single.name, 'Аптека «Европа»');
      final route = await client.route(home, places.single.location);
      expect(route.totalDistance, 300);

      // Same request as places() and route() in web/mobile_api/dgis.py.
      final [search, routing] = seen;
      expect(search.method, 'GET');
      expect(search.url.origin, 'https://catalog.api.2gis.com');
      expect(search.url.path, '/3.0/items');
      expect(search.url.queryParameters, {
        'q': 'аптека',
        'location': '${home.lon},${home.lat}',
        'point': '${home.lon},${home.lat}',
        'radius': '3000',
        'sort': 'distance',
        'fields': 'items.point,items.address',
        'page_size': '5',
        'locale': 'ru_KZ',
        'key': _dgisKey,
      });
      expect(routing.url.origin, 'https://routing.api.2gis.com');
      expect(routing.url.path, '/routing/7.0.0/global');
      expect(routing.url.queryParameters, {'key': _dgisKey});
      expect(jsonDecode(routing.body), {
        'points': [
          {'type': 'walking', 'lon': home.lon, 'lat': home.lat, 'start': true},
          {'type': 'walking', 'lon': goal.lon, 'lat': goal.lat},
        ],
        'transport': 'walking',
        'output': 'detailed',
        'locale': 'ru',
      });
      for (final request in seen) {
        expect(
          request.headers.keys.map((k) => k.toLowerCase()),
          isNot(contains('authorization')),
          reason: 'the website key is not for 2GIS',
        );
      }
    });

    test('a refusal from 2GIS is speakable and never holds the key', () async {
      var calls = 0;
      DgisClient answering(Future<http.Response> Function(Uri url) answer) =>
          DgisClient(
            dgis: dgis(_dgisKey),
            access: CloudAccess(baseUrl: '', store: MemoryCloudTokenStore()),
            client: MockClient((request) {
              calls++;
              return answer(request.url);
            }),
          );
      DgisClient fixed(String body, int status) =>
          answering((_) async => http.Response(body, status));

      // Real answers to a wrong key, 2026-12-19: Places says it in meta.code
      // of an HTTP 200 answer, Routing in the HTTP status.
      const badKeyPlaces =
          '{"meta":{"api_version":"3.0.22403","code":403,"error":{"message":'
          '"Authorization error, incorrect key.","type":"forbidden"}}}';
      const badKeyRouting = '{"type":"forbidden","message":"invalid_key"}';
      await expectLater(
        fixed(badKeyPlaces, 200).nearest(PlaceCategory.pharmacy, home),
        says('Ключ 2ГИС не принят'),
      );
      await expectLater(
        fixed(badKeyRouting, 403).route(home, goal),
        says('Ключ 2ГИС не принят'),
      );
      await expectLater(
        fixed('{"meta":{"code":429}}', 200).nearest(PlaceCategory.store, home),
        says('через минуту'),
      );
      expect(
        await fixed(
          '{"meta":{"code":404}}',
          200,
        ).nearest(PlaceCategory.store, home),
        isEmpty,
      );
      await expectLater(
        fixed('', 204).route(home, goal),
        says('маршрут не найден'),
      );
      await expectLater(
        fixed('<html>', 200).route(home, goal),
        says('непонятный ответ'),
      );
      await expectLater(
        fixed('{"meta":"odd"}', 500).nearest(PlaceCategory.store, home),
        says('временно недоступен'),
      );

      // The network error text has the URL with the key in it.
      try {
        await answering(
          (url) async => throw http.ClientException('failed', url),
        ).nearest(PlaceCategory.store, home);
        fail('no error');
      } on NavigationException catch (e) {
        expect(e.spokenMessage, contains('Проверьте интернет'));
        expect('$e', isNot(contains(_dgisKey)));
      }

      calls = 0;
      await expectLater(
        fixed('{}', 200).route(home, north(20500)),
        says('слишком далеко'),
      );
      expect(calls, 0, reason: 'a far route does not spend the key limit');
    });
  });

  group('RouteGuide', () {
    RouteGuide guide() => RouteGuide(
      route: DgisClient.parseRoute(routeJson()),
      destination: goal,
      destinationName: 'Магнум',
    );

    test('announces the turn ahead, at the corner, then arrival', () {
      final g = guide();
      expect(
        g.introduction,
        'Маршрут до цели: 300 метров. Начало движения на север.',
      );
      expect(g.onFix(LocationFix(north(100))).event, GuideEvent.none);
      final ahead = g.onFix(LocationFix(north(170)));
      expect(ahead.message, 'Через 30 метров: поворот направо на ул. Абая.');
      expect(g.onFix(LocationFix(north(175))).event, GuideEvent.none);
      expect(
        g.onFix(LocationFix(north(195))).message,
        'Поворот направо на ул. Абая.',
      );
      expect(g.onFix(LocationFix(east(50, corner))).event, GuideEvent.none);
      final done = g.onFix(
        LocationFix(east(85, corner), heading: 90, speed: 1.2),
      );
      expect(done.event, GuideEvent.arrived);
      expect(done.message, contains('Магнум'));
      expect(done.message, contains('прямо впереди'));
      expect(done.message, contains('Включите обнаружение'));
      expect(g.finished, isTrue);
    });

    test('a route that doubles back does not announce a later turn first', () {
      // 100 m north, back south on a path 10 m east, then 150 m east: the
      // second turn is 10 m from the start, the first one 100 m away.
      final top = north(100), back = east(10), end = east(150, back);
      final route = DgisClient.parseRoute({
        'status': 'OK',
        'result': [
          {
            'total_distance': 360,
            'maneuvers': [
              {
                'comment': 'Начало движения на север',
                'outcoming_path': {
                  'geometry': [
                    {
                      'selection': line([home, north(50), top]),
                    },
                  ],
                },
              },
              {
                'comment': 'Разворот направо',
                'outcoming_path': {
                  'geometry': [
                    {
                      'selection': line([top, east(10, top), back]),
                    },
                  ],
                },
              },
              {
                'comment': 'Поворот налево',
                'outcoming_path': {
                  'geometry': [
                    {
                      'selection': line([back, end]),
                    },
                  ],
                },
              },
              {'comment': 'finish'},
            ],
          },
        ],
      });
      final g = RouteGuide(
        route: route,
        destination: end,
        destinationName: 'Аптека',
      );
      expect(g.onFix(const LocationFix(home)).event, GuideEvent.none);
      expect(g.onFix(LocationFix(north(30))).event, GuideEvent.none);
      expect(
        g.onFix(LocationFix(north(70))).message,
        'Через 30 метров: разворот направо.',
      );
      expect(g.onFix(LocationFix(north(98))).message, 'Разворот направо.');
      expect(g.onFix(LocationFix(north(60, back))).event, GuideEvent.none);
      expect(
        g.onFix(LocationFix(north(30, back))).message,
        'Через 30 метров: поворот налево.',
      );
      expect(g.onFix(LocationFix(north(5, back))).message, 'Поворот налево.');
    });

    test('a turn passed between two fixes is said as passed', () {
      final g = guide();
      expect(g.onFix(LocationFix(north(150))).event, GuideEvent.none);
      // The next fix is already 20 m past the corner.
      expect(
        g.onFix(LocationFix(east(20, corner))).message,
        'Вы прошли: поворот направо на ул. Абая.',
      );
    });

    test('off route needs two good fixes; inaccurate fixes are ignored', () {
      final g = guide();
      final away = east(120, north(100));
      expect(g.onFix(LocationFix(away, accuracy: 80)).event, GuideEvent.none);
      expect(g.onFix(LocationFix(away)).event, GuideEvent.none);
      expect(g.onFix(LocationFix(away)).event, GuideEvent.offRoute);
    });
  });

  group('NavigationAssistant', () {
    late FakeLocation location;
    late FakeMaps maps;
    late List<String> spoken;
    late FakeCompass compass;
    late NavigationAssistant assistant;
    late List<bool> guidingChanges;
    var now = DateTime(2026, 12, 2, 12);

    setUp(() {
      location = FakeLocation();
      maps = FakeMaps();
      spoken = [];
      compass = FakeCompass();
      guidingChanges = [];
      assistant = NavigationAssistant(
        speak: (text) async => spoken.add(text),
        search: maps,
        router: maps,
        location: location,
        compass: compass,
        declination: (_) async => 0,
        onGuidingChanged: guidingChanges.add,
        gpsRetryDelay: const Duration(milliseconds: 20),
        clock: () => now,
      );
    });

    Future<void> startGuiding() async {
      maps.places = [
        Place(name: 'Аптека', address: '', location: goal, distance: 220),
      ];
      await assistant.findNearest(PlaceCategory.pharmacy); // Guides at once.
    }

    test('guidance start and end are reported (screen stays on)', () async {
      await startGuiding();
      expect(guidingChanges, [true]);
      location.controller.add(LocationFix(east(90, corner)));
      await pumpEventQueue();
      expect(guidingChanges, [true, false]); // arrived
      await assistant.startRoute();
      await assistant.stopRoute();
      expect(guidingChanges, [true, false, true, false]);
    });

    test('GPS loss and return are both spoken, once', () async {
      await startGuiding();
      location.controller
        ..addError(Exception('no signal'))
        ..addError(Exception('no signal'));
      await pumpEventQueue();
      expect(spoken.where((t) => t.contains('GPS потерян')), hasLength(1));
      location.controller.add(LocationFix(north(50)));
      await pumpEventQueue();
      expect(spoken.last, 'Сигнал GPS восстановлен. Продолжаю ведение.');
      await assistant.stopRoute();
    });

    test('a turn waits for a long answer to end', () async {
      var busy = true;
      final waiting = NavigationAssistant(
        speak: (text) async => spoken.add(text),
        voiceBusy: () => busy,
        busyRetryDelay: const Duration(milliseconds: 20),
        search: maps,
        router: maps,
        location: location,
        compass: compass,
        declination: (_) async => 0,
      );
      maps.places = [
        Place(name: 'Аптека', address: '', location: goal, distance: 220),
      ];
      await waiting.findNearest(PlaceCategory.pharmacy);
      spoken.clear();
      location.controller.add(LocationFix(north(170)));
      await Future<void>.delayed(const Duration(milliseconds: 50));
      expect(spoken, isEmpty);
      busy = false; // The user stands still: no new fix comes.
      await Future<void>.delayed(const Duration(milliseconds: 50));
      expect(spoken, ['Через 30 метров: поворот направо на ул. Абая.']);
      busy = true;
      location.controller.add(LocationFix(north(190)));
      await pumpEventQueue();
      await waiting.stopRoute();
      busy = false;
      await Future<void>.delayed(const Duration(milliseconds: 50));
      expect(spoken, hasLength(1), reason: 'nothing after the route is over');
      await waiting.dispose();
    });

    test('an ended GPS stream is opened again while guiding', () async {
      await startGuiding();
      expect(location.listens, 1);
      final ended = location.controller;
      location.controller = StreamController<LocationFix>.broadcast();
      await ended.close();
      await pumpEventQueue();
      expect(spoken.last, contains('GPS потерян'));
      await Future<void>.delayed(const Duration(milliseconds: 60));
      expect(location.listens, 2);
      location.controller.add(LocationFix(north(195)));
      await pumpEventQueue();
      expect(spoken, contains('Сигнал GPS восстановлен. Продолжаю ведение.'));
      expect(spoken.last, 'Поворот направо на ул. Абая.');
      await assistant.stopRoute();
    });

    test('compass heading is corrected to true north', () async {
      maps.places = [
        Place(name: 'Magnum', address: '', location: north(200), distance: 200),
      ];
      // The compass reads 330° (magnetic); with 30° east declination the
      // phone faces true north, straight at the shop.
      compass.value = 330;
      final corrected = NavigationAssistant(
        speak: (text) async {},
        search: maps,
        router: maps,
        location: location,
        compass: compass,
        declination: (_) async => 30,
      );
      expect(
        await corrected.findNearest(PlaceCategory.magnum),
        contains('по прямой, прямо впереди.'),
      );
      compass.value = 330; // Uncorrected, the shop seems to the right.
      expect(
        await assistant.findNearest(PlaceCategory.magnum),
        contains('по прямой, впереди справа.'),
      );
    });

    test('distance before a place is declined', () {
      expect(NavigationAssistant.prepositional(200), '200 метрах');
      expect(NavigationAssistant.prepositional(1000), '1 километре');
      expect(NavigationAssistant.prepositional(2000), '2 километрах');
      expect(NavigationAssistant.prepositional(5000), '5 километрах');
      expect(NavigationAssistant.prepositional(1200), '1,2 километра');
    });

    test('find nearest, then route and guide to arrival', () async {
      maps.places = [
        Place(
          name: 'Magnum',
          address: 'Абая, 12',
          location: goal,
          distance: distanceMeters(home, goal),
        ),
      ];
      final found = await assistant.findNearest(PlaceCategory.magnum);
      expect(spoken, ['Ищу, подождите.']);
      // Found and guided in one answer; no "веди" needed.
      expect(found, startsWith('Ближайший Магнум в 200 метрах по прямой.'));
      expect(found, contains('Адрес: Абая, 12.'));
      expect(found, contains('Маршрут до цели: 300 метров.'));
      expect(found, contains('только подсказка'));
      expect(found, isNot(contains('«веди»')));
      expect(maps.routes, 1);
      expect(assistant.guiding, isTrue);
      location.controller.add(LocationFix(north(195)));
      location.controller.add(LocationFix(east(90, corner)));
      await pumpEventQueue();
      expect(spoken.last, contains('Вы рядом с целью'));
      expect(assistant.guiding, isFalse);
      expect(await assistant.startRoute(), isNot(contains('только подсказка')));
      expect(await assistant.stopRoute(), 'Маршрут отменён.');
      expect(await assistant.stopRoute(), 'Маршрут не был запущен.');
    });

    test('compass gives direction while standing still', () async {
      maps.places = [
        Place(name: 'Magnum', address: '', location: goal, distance: 224),
      ];
      // Facing north; the shop is north-east (200 m north, 100 m east).
      compass.value = 0;
      final found = await assistant.findNearest(PlaceCategory.magnum);
      expect(found, contains('по прямой, впереди справа.'));
      expect(found, isNot(contains('держите телефон')));
      expect(compass.running, isTrue); // Kept on while guiding.

      compass.value = 270; // Facing west: the route starts to the north.
      final started = await assistant.startRoute();
      expect(started, contains('Направление движения: справа.'));
      expect(compass.running, isTrue); // Kept on while guiding.

      compass.value = 270; // Facing west near the goal (east): it is behind.
      location.controller.add(LocationFix(east(85, corner)));
      await pumpEventQueue();
      expect(spoken.last, contains('позади вас'));
      expect(compass.running, isFalse);
    });

    test('walking course wins over the compass', () async {
      maps.places = [
        Place(name: 'Magnum', address: '', location: east(300), distance: 300),
      ];
      compass.value = 90; // Phone points east...
      location.fix = const LocationFix(home, heading: 180, speed: 1.3);
      final found = await assistant.findNearest(PlaceCategory.magnum);
      expect(found, contains('слева')); // ...but the user walks south.
    });

    test('without any heading the user is told how to get one', () async {
      maps.places = [
        Place(name: 'Аптека', address: '', location: goal, distance: 224),
      ];
      final found = await assistant.findNearest(PlaceCategory.pharmacy);
      expect(found, contains('держите телефон камерой вперёд'));
      expect(await assistant.startRoute(), isNot(contains('Направление')));
      expect(await assistant.stopRoute(), 'Маршрут отменён.');
      expect(compass.running, isFalse);
    });

    test('any place by name: found, named and guided to', () async {
      maps.places = [
        Place(
          name: 'Coffee Boom',
          address: 'Абая, 3',
          location: goal,
          distance: distanceMeters(home, goal),
        ),
      ];
      final found = await assistant.findNearest(const SpokenPlace('кафе'));
      expect(maps.lastQuery, const SpokenPlace('кафе'));
      expect(
        found,
        startsWith(
          'Ближайшее по запросу «кафе»: «Coffee Boom», в 200 метрах по прямой.',
        ),
      );
      expect(found, contains('Маршрут до цели: 300 метров.'));
      expect(assistant.guiding, isTrue);
      location.controller.add(LocationFix(north(195)));
      location.controller.add(LocationFix(east(90, corner)));
      await pumpEventQueue();
      expect(spoken.last, contains('Вы рядом с целью: Coffee Boom'));
    });

    test('a category names the place when 2GIS has a name', () async {
      maps.places = [
        Place(name: 'Small', address: '', location: goal, distance: 224),
      ];
      expect(
        await assistant.findNearest(PlaceCategory.store),
        startsWith('Ближайший магазин «Small» в 200 метрах по прямой'),
      );
      await assistant.stopRoute();
    });

    test('a route error still reports the place; "веди" retries', () async {
      maps.places = [
        Place(name: 'Аптека', address: '', location: goal, distance: 224),
      ];
      maps.routeError = const NavigationException(
        'Пешеходный маршрут не найден.',
      );
      final found = await assistant.findNearest(PlaceCategory.pharmacy);
      expect(found, startsWith('Ближайшая аптека в 200 метрах по прямой.'));
      expect(found, contains('Пешеходный маршрут не найден. Скажите «веди»'));
      expect(assistant.guiding, isFalse);
      expect(compass.running, isFalse);
      maps.routeError = null;
      expect(await assistant.startRoute(), startsWith('Маршрут до цели'));
      expect(assistant.guiding, isTrue);
      await assistant.stopRoute();
    });

    test('route needs a target; errors are spoken, nothing found', () async {
      expect(await assistant.startRoute(), contains('Сначала найдите место'));
      expect(
        await assistant.findNearest(PlaceCategory.pharmacy),
        'Поблизости не найдено: аптека.',
      );
      location.error = const NavigationException('Геолокация выключена.');
      expect(
        await assistant.findNearest(PlaceCategory.busStop),
        'Геолокация выключена.',
      );
    });

    test('off route rebuilds at most once per interval', () async {
      maps.places = [
        Place(name: 'Аптека', address: '', location: goal, distance: 220),
      ];
      await assistant.findNearest(PlaceCategory.pharmacy);
      final away = LocationFix(east(150, north(100)));
      for (var i = 0; i < 4; i++) {
        location.controller.add(away);
      }
      await pumpEventQueue();
      expect(maps.routes, 2);
      expect(spoken, contains('Вы отошли от маршрута. Перестраиваю.'));
      // Off again within the interval: said now, rebuilt later.
      location.controller
        ..add(away)
        ..add(away);
      await pumpEventQueue();
      expect(maps.routes, 2);
      expect(
        spoken.last,
        'Вы снова отошли от маршрута. Перестрою через несколько секунд.',
      );
      now = now.add(const Duration(seconds: 31));
      location.controller
        ..add(away)
        ..add(away);
      await pumpEventQueue();
      expect(maps.routes, 3);
      await assistant.dispose();
    });
  });

  test('a deferred rebuild runs when the interval ends', () async {
    final location = FakeLocation(), maps = FakeMaps();
    final spoken = <String>[];
    final assistant = NavigationAssistant(
      speak: (text) async => spoken.add(text),
      search: maps,
      router: maps,
      location: location,
      compass: FakeCompass(),
      declination: (_) async => 0,
      rerouteInterval: const Duration(milliseconds: 80),
    );
    maps.places = [
      Place(name: 'Аптека', address: '', location: goal, distance: 220),
    ];
    await assistant.findNearest(PlaceCategory.pharmacy);
    final away = LocationFix(east(150, north(100)));
    for (var i = 0; i < 4; i++) {
      location.controller.add(away);
    }
    await pumpEventQueue();
    expect(maps.routes, 2);
    location.controller
      ..add(away)
      ..add(away);
    await pumpEventQueue();
    expect(spoken.last, contains('Перестрою через несколько секунд'));
    // The user stands still off the route: no new fixes arrive.
    await Future<void>.delayed(const Duration(milliseconds: 150));
    expect(maps.routes, 3);
    await assistant.dispose();
  });

  group('NativeCompass', () {
    test('keeps only fresh, reliable headings', () {
      var now = DateTime(2026, 12, 2, 12);
      final native = NativeCompass(clock: () => now);
      native.onEvent({'heading': 370.0, 'accuracy': 3});
      expect(native.heading, closeTo(10, 1e-9));
      now = now.add(const Duration(seconds: 3));
      expect(native.heading, isNull);
      native.onEvent({'heading': 90, 'accuracy': 0});
      expect(native.heading, isNull);
      native.onEvent('garbage');
      expect(native.heading, isNull);
    });
  });

  group('voice commands', () {
    test('parser and router recognise navigation phrases', () {
      expect(
        VoiceCommandParser.parse('Найди ближайший Магнум!'),
        VoiceCommand.findPlace,
      );
      expect(
        VoiceCommandParser.place('где ближайшая аптека'),
        PlaceCategory.pharmacy,
      );
      expect(VoiceCommandParser.parse('Веди'), VoiceCommand.startRoute);
      expect(
        VoiceCommandParser.parse('отмени маршрут'),
        VoiceCommand.stopRoute,
      );
      expect(VoiceCommandParser.parse('стоп'), VoiceCommand.stop);
      expect(VoiceCommandParser.parse('найди магнум'), VoiceCommand.unknown);

      final router = VoiceCommandRouter()..begin(1);
      expect(
        router.route('найди ближайшую остановку', session: 1, isFinal: true),
        VoiceCommand.findPlace,
      );
      expect(router.lastPlace, PlaceCategory.busStop);
      router.begin(2);
      expect(
        router.route(
          'найди ближайший магнум',
          session: 2,
          isFinal: true,
          alternatives: ['найди ближайший магазин'],
        ),
        VoiceCommand.unknown,
      );
      expect(router.lastRejection, 'alternatives_conflict');
    });

    test('any place can be named in free speech', () {
      PlaceQuery? place(String text) => VoiceCommandParser.spokenPlace(text);
      expect(place('найди кафе'), const SpokenPlace('кафе'));
      expect(
        place('эй нави найди мне пожалуйста ближайший банкомат'),
        const SpokenPlace('банкомат'),
      );
      expect(
        place('найди магазин одежды рядом'),
        const SpokenPlace('магазин одежды'),
      );
      expect(place('где находится ближайшая аптека'), PlaceCategory.pharmacy);
      expect(place('где найти магазин'), PlaceCategory.store);
      expect(place('веди в магнум'), PlaceCategory.magnum);
      expect(place('отведи меня до остановки'), PlaceCategory.busStop);
      for (final text in [
        'веди',
        'стоп',
        'найди',
        'найди [unk]',
        'не найди кафе',
        'где я',
        'что впереди',
        'найди очень длинное название места из шести слов',
      ]) {
        expect(place(text), isNull, reason: text);
      }
    });

    test('free speech names a place but never overrides a command', () {
      final router = VoiceCommandRouter();
      VoiceCommand route(
        String raw,
        String? free, {
        List<String> alternatives = const [],
      }) {
        router.begin(router.hashCode);
        return router.route(
          raw,
          session: router.hashCode,
          isFinal: true,
          alternatives: alternatives,
          freeText: free,
        );
      }

      // The grammar did not know the word; the free decode did.
      expect(route('найди', 'найди кафе'), VoiceCommand.findPlace);
      expect(router.lastPlace, const SpokenPlace('кафе'));
      // A grammar place forced onto other speech: the free text wins.
      expect(
        route('найди ближайший магазин', 'найди банкомат'),
        VoiceCommand.findPlace,
      );
      expect(router.lastPlace, const SpokenPlace('банкомат'));
      // Conflicting grammar alternatives are settled by the free text.
      expect(
        route(
          'найди ближайший магнум',
          'найди магнум',
          alternatives: ['найди ближайший магазин'],
        ),
        VoiceCommand.findPlace,
      );
      expect(router.lastPlace, PlaceCategory.magnum);
      expect(route('веди', 'веди в аптеку'), VoiceCommand.findPlace);
      expect(router.lastPlace, PlaceCategory.pharmacy);
      expect(route('веди', 'веди'), VoiceCommand.startRoute);
      expect(router.lastPlace, isNull);
      // Safety and camera commands are never replaced.
      expect(route('стоп', 'найди кафе'), VoiceCommand.stop);
      expect(router.lastPlace, isNull);
      expect(route('привет', 'привет как дела'), VoiceCommand.unknown);
      expect(router.lastRejection, 'primary_unknown');
    });

    test('no navigation phrase starts with another command phrase', () {
      final all = VoiceCommandRouter.phrases.keys.toList();
      for (final a in all) {
        for (final b in all) {
          if (a != b) expect(b.startsWith('$a '), isFalse, reason: '$b / $a');
        }
      }
    });

    test(
      'handler delegates to navigation and reports when unavailable',
      () async {
        final calls = <String>[];
        final handler = VoiceCommandHandler(
          start: () async => true,
          stop: () async {},
          scene: LocalSceneDescription(() => ''),
          previousMessage: () => '',
          setWarnings: (_) {},
          navigation: _RecordingNavigation(calls),
        );
        expect(await handler.handle('где ближайший магазин'), 'find store');
        expect(await handler.handle('веди'), 'start');
        expect(await handler.handle('закончи маршрут'), 'stop');
        expect(await handler.handle('найди кафе'), 'find кафе');
        expect(await handler.handle('веди в аптеку'), 'find pharmacy');
        expect(calls, [
          'find store',
          'start',
          'stop',
          'find кафе',
          'find pharmacy',
        ]);
        final bare = VoiceCommandHandler(
          start: () async => true,
          stop: () async {},
          scene: LocalSceneDescription(() => ''),
          previousMessage: () => '',
          setWarnings: (_) {},
        );
        expect(await bare.handle('веди'), 'Навигация недоступна');
      },
    );
  });
}

class _RecordingNavigation implements NavigationActions {
  _RecordingNavigation(this.calls);
  final List<String> calls;
  @override
  bool guiding = false;
  @override
  Future<String> findNearest(PlaceQuery place) async =>
      _log('find ${place is PlaceCategory ? place.name : place.query}');
  @override
  Future<String> startRoute() async => _log('start');
  @override
  Future<String> stopRoute() async => _log('stop');
  String _log(String value) {
    calls.add(value);
    return value;
  }
}
