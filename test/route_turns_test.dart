import 'package:flutter_test/flutter_test.dart';
import 'package:navisense/services/navigation/dgis_client.dart';
import 'package:navisense/services/navigation/geo.dart';
import 'package:navisense/services/navigation/route_guide.dart';

const home = LatLng(43.2380, 76.9450);

/// Meters north and east of [home].
LatLng at(double north, double east) => LatLng(
  home.lat + north / 111195,
  home.lon + east / (111195 * 0.7288), // cos(43.238°)
);

/// What 2GIS sends for a walk: "start" with the whole line cut into styled
/// pieces, and "finish". Made-up coordinates.
WalkingRoute walk(
  List<(String, List<LatLng>)> pieces,
) => DgisClient.parseRoute({
  'status': 'OK',
  'result': [
    {
      'maneuvers': [
        {
          'type': 'begin',
          'comment': 'start',
          'outcoming_path': {
            'geometry': [
              for (final (style, points) in pieces)
                {
                  'style': style,
                  'selection':
                      'LINESTRING(${points.map((p) => '${p.lon} ${p.lat}').join(', ')})',
                },
            ],
          },
        },
        {'type': 'end', 'comment': 'finish'},
      ],
    },
  ],
});

/// "200 поворот направо": meters along the route and the phrase.
List<String> said(WalkingRoute route) {
  final along = cumulativeDistances(route.path);
  return [
    for (final step in route.steps)
      if (step.spoken) '${along[step.pathIndex!].round()} ${step.instruction}',
  ];
}

void main() {
  group('turns from the route line', () {
    test('a right and a left corner', () {
      final route = walk([
        (
          'normal',
          [at(0, 0), at(100, 0), at(200, 0), at(200, 80), at(300, 80)],
        ),
      ]);
      expect(said(route), ['200 поворот направо', '280 поворот налево']);
    });

    test('a rounded corner is one turn', () {
      final route = walk([
        (
          'normal',
          [
            at(0, 0),
            at(100, 0),
            at(104, 1),
            at(107, 4),
            at(108, 8),
            at(108, 90),
          ],
        ),
      ]);
      expect(said(route), ['100 поворот направо']);
    });

    test('a step aside, a slight bend and drawing noise are not turns', () {
      final route = walk([
        (
          'normal',
          [
            at(0, 0),
            at(60, 0),
            at(60, 4), // 4 m aside, then on in the same direction
            at(120, 4),
            at(180, 34), // 27°
            at(240, 64),
            at(240.2, 64.4),
            at(300, 94),
          ],
        ),
      ]);
      expect(said(route), isEmpty);
    });

    test('the way back along the other side is a turn back', () {
      final route = walk([
        ('normal', [at(0, 0), at(100, 0), at(100, 3), at(0, 3)]),
      ]);
      expect(said(route), ['100 разворот']);
    });

    test('the first meters, from the GPS position to the path, are silent', () {
      final route = walk([
        ('normal', [at(0, 0), at(0, 5), at(100, 5)]),
      ]);
      expect(said(route), isEmpty);
    });

    test('crossings and stairs come from the styles', () {
      final route = walk([
        ('normal', [at(0, 0), at(100, 0)]),
        ('crosswalk', [at(100, 0), at(107, 0)]),
        ('normal', [at(107, 0), at(110, 0)]), // a safety island
        ('crosswalk', [at(110, 0), at(117, 0)]),
        ('park_path', [at(117, 0), at(200, 0)]),
        ('stairway', [at(200, 0), at(200, 6)]),
        ('normal', [at(200, 6), at(200, 90)]),
      ]);
      expect(said(route), [
        '100 переход через дорогу',
        '200 поворот направо',
        '200 лестница',
      ]);
    });

    test('turns sent by 2GIS itself are kept', () {
      final route = DgisClient.parseRoute({
        'status': 'OK',
        'result': [
          {
            'maneuvers': [
              for (final (comment, points) in [
                ('start', [at(0, 0), at(100, 0)]),
                ('Поворот направо на ул. Абая', [at(100, 0), at(100, 90)]),
              ])
                {
                  'comment': comment,
                  'outcoming_path': {
                    'geometry': [
                      {
                        'style': 'normal',
                        'selection':
                            'LINESTRING(${points.map((p) => '${p.lon} ${p.lat}').join(', ')})',
                      },
                    ],
                  },
                },
            ],
          },
        ],
      });
      expect(said(route), ['100 Поворот направо на ул. Абая']);
    });
  });

  group('guidance over the line', () {
    RouteGuide guideOver(WalkingRoute route) => RouteGuide(
      route: route,
      destination: route.path.last,
      destinationName: 'Аптека',
    );

    /// Phrases of a walk straight along the route, a fix every [step] meters.
    List<String> phrases(WalkingRoute route, {double step = 1}) {
      final guide = guideOver(route);
      final along = cumulativeDistances(route.path);
      final result = <String>[];
      for (var s = 0.0; s <= along.last; s += step) {
        final i = along.indexWhere((a) => a >= s).clamp(1, along.length - 1);
        final t = (s - along[i - 1]) / (along[i] - along[i - 1]);
        final a = route.path[i - 1], b = route.path[i];
        final update = guide.onFix(
          LocationFix(
            LatLng(a.lat + (b.lat - a.lat) * t, a.lon + (b.lon - a.lon) * t),
            accuracy: 5,
          ),
        );
        if (update.event == GuideEvent.instruction) result.add(update.message);
      }
      return result;
    }

    test('a crossing right after a turn is said with it, then by itself', () {
      final route = walk([
        ('normal', [at(0, 0), at(100, 0), at(100, 10)]),
        ('crosswalk', [at(100, 10), at(100, 22)]),
        ('normal', [at(100, 22), at(100, 200)]),
      ]);
      expect(phrases(route), [
        'Через 40 метров: поворот направо, затем переход через дорогу.',
        'Примерно через 10 метров: поворот направо, затем переход через дорогу.',
        'Переход через дорогу.',
      ]);
    });

    test('the next turn is named only after the one before it', () {
      final route = walk([
        ('normal', [at(0, 0), at(100, 0), at(100, 30), at(200, 30)]),
      ]);
      expect(phrases(route), [
        'Через 40 метров: поворот направо.',
        'Примерно через 10 метров: поворот направо.',
        'Через 30 метров: поворот налево.',
        'Примерно через 10 метров: поворот налево.',
      ]);
    });

    test('a turn already made is not given as an order', () {
      final guide = guideOver(
        walk([
          ('normal', [at(0, 0), at(100, 0), at(100, 200)]),
        ]),
      );
      guide.onFix(LocationFix(at(50, 0), accuracy: 5));
      expect(
        guide.onFix(LocationFix(at(100, 20), accuracy: 5)).message,
        'Вы прошли: поворот направо.',
      );
    });

    test('a parallel leg 16 m away does not swallow the turns', () {
      final guide = guideOver(
        walk([
          ('normal', [at(0, 0), at(100, 0), at(100, 16), at(-200, 16)]),
        ]),
      );
      // GPS reads 10 m to the east: closer to the way back (6 m).
      guide.onFix(LocationFix(at(30, 0), accuracy: 10));
      expect(
        guide.onFix(LocationFix(at(50, 10), accuracy: 10)).event,
        GuideEvent.none,
      );
      expect(
        guide.onFix(LocationFix(at(62, 10), accuracy: 10)).message,
        startsWith('Через 40 метров: поворот направо'),
      );
    });
  });
}
