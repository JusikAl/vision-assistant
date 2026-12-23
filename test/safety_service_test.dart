import 'package:flutter_test/flutter_test.dart';
import 'package:navisense/core/safety_config.dart';
import 'package:navisense/services/haptic_alert_service.dart';
import 'package:navisense/services/safety_service.dart';

Map<String, dynamic> object(
  String name, {
  double x = 40,
  double confidence = .9,
  double width = 20,
}) => {
  'class_name': name,
  'confidence': confidence,
  'bbox': [x, 30.0, x + width, 80.0],
};

void main() {
  late DateTime now;
  late SafetyService service;
  setUp(() {
    now = DateTime(2026);
    service = SafetyService(clock: () => now);
  });
  List<SafetyAlert> frame(
    List<dynamic> objects, {
    bool depth = false,
    double age = 0,
  }) => service.evaluate(
    detections: objects,
    imageWidth: 100,
    imageHeight: 100,
    allowReliableDepth: depth,
    frameAgeMs: age,
  );
  List<SafetyAlert> confirm(List<dynamic> objects, {bool depth = false}) {
    frame(objects, depth: depth);
    now = now.add(const Duration(milliseconds: 300));
    return frame(objects, depth: depth);
  }

  test('requires two stable frames; never warns from one detection', () {
    expect(frame([object('Stairs')]), isEmpty);
    now = now.add(const Duration(milliseconds: 300));
    expect(frame([object('Stairs', x: 41)]).single.text, 'Впереди лестница');
  });
  test('direction comes from center; priority does not come from box size', () {
    final alerts = confirm([
      object('Car', x: 1, width: 2),
      object('Car', x: 75),
    ]);
    expect(alerts.map((a) => a.text), ['Впереди несколько автомобилей']);
    expect(alerts.every((a) => a.priority == 2), isTrue);
  });
  test('class priorities and road context are distinct', () {
    final alerts = confirm([
      object('Person'),
      object('Car'),
      object('Stairs'),
      object('Road'),
      object('Building'),
      object('Pedestrian crosswalk'),
    ]);
    expect(alerts.map((a) => a.priority), [3, 3, 3]);
    expect(
      alerts.firstWhere((a) => a.key.startsWith('stairs')).text,
      'Впереди лестница',
    );
  });
  test(
    'low confidence, non-finite, malformed and unknown objects are rejected',
    () {
      expect(
        confirm([
          object('Person', confidence: .12),
          object('Car', confidence: double.nan),
          object('Dog', confidence: 1.2),
          {
            'class_name': 'Car',
            'confidence': .9,
            'bbox': [0, 0, 0, 1],
          },
          {
            'class_name': 'Car',
            'confidence': .9,
            'bbox': [0, 0, double.infinity, 1],
          },
          object('unknown'),
          object('Car', x: -3),
        ]),
        isEmpty,
      );
    },
  );
  test('per-class thresholds tuned by F2 on the ROD validation split', () {
    // assets/config/safety_thresholds.json: F2 maximum on validation, grid
    // 0.10..0.70; 0.10 is the decoder floor.
    expect(SafetyService.minConfidence('Person'), .15);
    expect(SafetyService.minConfidence('stairs'), .10);
    expect(SafetyService.minConfidence('guard rail'), .10);
    expect(SafetyService.minConfidence('bus'), .25);
    expect(SafetyService.minConfidence('Teraffic Barrel'), .30);
    expect(SafetyService.minConfidence('bicycle rack'), .40);
    expect(SafetyService.minConfidence('road'), isNull);
    expect(confirm([object('Bicycle Rack', confidence: .35)]), isEmpty);
  });
  test('a weak object is silent until one confident frame, then announced', () {
    // safety_loop.speech_min_confidence: .20 is above the person threshold, so
    // the person is tracked, but only a confident frame starts the speech.
    expect(SafetyConfig.current.speechMinConfidence, .40);
    expect(confirm([object('Person', confidence: .2)]), isEmpty);
    now = now.add(const Duration(milliseconds: 300));
    expect(frame([object('Person', confidence: .39)]), isEmpty);
    now = now.add(const Duration(milliseconds: 300));
    expect(
      frame([object('Person', confidence: .40)]).single.key,
      'person:center',
    );
    now = now.add(const Duration(milliseconds: 300));
    expect(
      frame([object('Person', confidence: .2)]).single.key,
      'person:center',
    );
  });
  group('geo-adaptive thresholds tau(c, z)', () {
    const roadway = GeoContext(zone: GeoZone.roadway, mode: ThresholdMode.geo);
    test('delta applies only to the class-zone pairs of the table', () {
      double? t(String c, GeoZone z, [ThresholdMode m = ThresholdMode.geo]) =>
          SafetyService.minConfidence(
            c,
            geo: GeoContext(zone: z, mode: m),
          );
      expect(t('bus', GeoZone.roadway), closeTo(.15, 1e-9)); // .25 - .10
      expect(t('electrical pole', GeoZone.entrance), .10); // at the floor
      expect(t('bike', GeoZone.crossing), .10); // already at the floor
      expect(t('person', GeoZone.stop), .10); // .15 - .10 -> floor .10
      expect(t('person', GeoZone.roadway), .15); // not lowered there
      expect(t('guard rail', GeoZone.entrance), .10);
      expect(t('dustbin', GeoZone.crossing), .25); // no pair: delta 0
      expect(t('car', GeoZone.roadway), .10); // already at the floor
      expect(t('bus', GeoZone.other), .25);
      // Uniform mode ignores the zone.
      expect(t('bus', GeoZone.roadway, ThresholdMode.uniform), .25);
      // The untuned server model keeps its own floor.
      expect(
        SafetyService.minConfidence('bus', serverModel: true, geo: roadway),
        .55,
      );
    });
    test('a bus at .20 warns near a road only in geo mode', () {
      List<SafetyAlert> run(GeoContext geo) {
        service.reset();
        // Confident enough to be announced; the second frame is the weak one.
        service.evaluate(
          detections: [object('Bus', confidence: .45)],
          imageWidth: 100,
          imageHeight: 100,
          geo: geo,
          frameSeq: 1,
        );
        now = now.add(const Duration(milliseconds: 300));
        return service.evaluate(
          detections: [object('Bus', confidence: .20)],
          imageWidth: 100,
          imageHeight: 100,
          geo: geo,
          frameSeq: 2,
        );
      }

      expect(run(GeoContext.none), isEmpty);
      expect(
        run(const GeoContext(zone: GeoZone.roadway)),
        isEmpty,
        reason: 'uniform mode',
      );
      final alert = run(roadway).single;
      expect(alert.frameSeq, 2);
      expect(alert.evidence.single.className, 'bus');
      expect(alert.evidence.single.threshold, closeTo(.15, 1e-9));
      expect(alert.evidence.single.confidence, closeTo(.20, 1e-9));
    });
  });
  test('LAN server detections keep the untuned thresholds', () {
    // The tuning covered only the on-device TFLite model.
    expect(SafetyService.minConfidence('Person', serverModel: true), .60);
    expect(SafetyService.minConfidence('car', serverModel: true), .55);
    expect(SafetyService.minConfidence('dog', serverModel: true), .60);
    expect(SafetyService.minConfidence('road', serverModel: true), isNull);
    List<SafetyAlert> server(List<dynamic> objects) => service.evaluate(
      detections: objects,
      imageWidth: 100,
      imageHeight: 100,
      serverModel: true,
    );
    server([object('Person', confidence: .4)]);
    now = now.add(const Duration(milliseconds: 300));
    expect(server([object('Person', confidence: .4)]), isEmpty);
    now = now.add(const Duration(milliseconds: 300));
    server([object('Person', confidence: .7)]);
    now = now.add(const Duration(milliseconds: 300));
    expect(
      server([object('Person', confidence: .7)]).single.key,
      'person:center',
    );
  });
  test('experimental depth orders same-priority alerts, nothing more', () {
    List<SafetyAlert> scene({required bool depth}) {
      service.reset();
      final objects = [
        {...object('Car', x: 5), 'distance_m': 4.0},
        {...object('Bike', x: 75, confidence: .6), 'distance_m': 1.0},
      ];
      frame(objects, depth: depth);
      now = now.add(const Duration(milliseconds: 300));
      return frame(objects, depth: depth);
    }

    final plain = scene(depth: false);
    expect(plain.map((a) => a.key), ['car:left', 'bike:right']);
    final ranked = scene(depth: true);
    // The nearer bike first; text and priority are unchanged.
    expect(ranked.map((a) => a.key), ['bike:right', 'car:left']);
    expect(ranked.map((a) => a.text), ['Справа велосипед', 'Слева автомобиль']);
    expect(ranked.map((a) => a.priority), [2, 2]);
    expect(SafetyService.rankingDistance({'distance_m': 0.1}), isNull);
    expect(
      SafetyService.rankingDistance({
        'distance_m': 2.0,
        'distance_age_ms': 900,
      }, frameAgeMs: 200),
      isNull,
    );
  });
  test('teleporting box cannot confirm; two hits in three results do', () {
    frame([object('Person', x: 1)]);
    now = now.add(const Duration(milliseconds: 300));
    expect(frame([object('Person', x: 75)]), isEmpty);
    now = now.add(const Duration(milliseconds: 300));
    expect(frame([]), isEmpty); // one missed result keeps the track
    now = now.add(const Duration(milliseconds: 300));
    expect(frame([object('Person', x: 75)]).single.key, 'person:right');
  });
  test('two missed results in a row reset an unconfirmed track', () {
    frame([object('Car')]);
    for (var i = 0; i < 2; i++) {
      now = now.add(const Duration(milliseconds: 300));
      expect(frame([]), isEmpty);
    }
    now = now.add(const Duration(milliseconds: 300));
    expect(frame([object('Car')]), isEmpty);
    now = now.add(const Duration(milliseconds: 300));
    expect(frame([object('Car')]), hasLength(1));
  });
  test('confirmed track keeps its identity through two missed results', () {
    final first = confirm([object('Car')]).single.cooldownKey;
    for (var i = 0; i < 2; i++) {
      now = now.add(const Duration(milliseconds: 300));
      expect(frame([]), isEmpty); // never a warning without a box
    }
    now = now.add(const Duration(milliseconds: 300));
    expect(frame([object('Car')]).single.cooldownKey, first);
  });
  test('same timestamp and a long frame gap cannot confirm', () {
    frame([object('Car')]);
    expect(frame([object('Car')]), isEmpty);
    now = now.add(const Duration(seconds: 2));
    expect(frame([object('Car')]), isEmpty);
  });
  test('direction hysteresis suppresses boundary jitter', () {
    frame([object('Person', x: 20)]); // center .30, left
    now = now.add(const Duration(milliseconds: 300));
    expect(frame([object('Person', x: 24)]).single.key, 'person:left');
    now = now.add(const Duration(milliseconds: 300));
    expect(frame([object('Person', x: 25)]).single.key, 'person:left');
  });
  test('duplicate objects coalesce and cannot confirm in one frame', () {
    expect(frame([object('Car'), object('Car')]), isEmpty);
    now = now.add(const Duration(milliseconds: 300));
    expect(frame([object('Car'), object('Car')]), hasLength(1));
  });
  test('each same-class object must be matched independently', () {
    frame([object('Person', x: 1)]);
    now = now.add(const Duration(milliseconds: 300));
    final alerts = frame([object('Person', x: 1), object('Person', x: 75)]);
    expect(alerts, hasLength(1));
    expect(alerts.single.key, 'person:left');
  });
  test(
    'reset and stale frame clear evidence, including across mode changes',
    () {
      expect(confirm([object('Stairs')]), isNotEmpty);
      service.reset();
      expect(frame([object('Stairs')]), isEmpty);
      expect(frame([object('Stairs')], age: 2000), isEmpty);
      now = now.add(const Duration(milliseconds: 300));
      expect(frame([object('Stairs')]), isEmpty);
    },
  );
  test('experimental distance alone is never spoken', () {
    final detection = object('Car')..['distance_m'] = .5;
    expect(confirm([detection], depth: true).single.text, 'Впереди автомобиль');
  });
  test(
    'distance includes network age, calibrated range and critical brevity',
    () {
      final detection = object('Car')
        ..addAll({
          'distance_m': 2.5,
          'distance_reliable': true,
          'distance_source': 'calibrated_metric',
          'distance_confidence': .9,
          'distance_age_ms': 500,
        });
      expect(
        SafetyService.reliableDistance(detection, frameAgeMs: 501),
        isNull,
      );
      expect(SafetyService.reliableDistance(detection, frameAgeMs: 500), 2.5);
      for (final distance in [.49, 5.01, double.nan, double.infinity]) {
        detection['distance_m'] = distance;
        expect(SafetyService.reliableDistance(detection), isNull);
      }
      detection['distance_m'] = 2.5;
      detection['class_name'] = 'Stairs';
      expect(confirm([detection], depth: true).single.text, 'Впереди лестница');
    },
  );
  test(
    'distance needs explicit reliable metric metadata, never used offline',
    () {
      final detection = object('Car')
        ..addAll({
          'distance_m': 2.5,
          'distance_reliable': true,
          'distance_confidence': .9,
          'distance_age_ms': 200,
          'distance_source': 'sensor_metric',
        });
      expect(confirm([detection]).single.text, 'Впереди автомобиль');
      expect(frame([detection], depth: true).single.text, contains('2,5'));
      detection['distance_age_ms'] = 1500;
      expect(frame([detection], depth: true).single.text, 'Впереди автомобиль');
    },
  );
  test(
    'trained barrel spelling is canonicalized; empty scene makes no claims',
    () {
      expect(
        confirm([object('Teraffic Barrel')]).single.key,
        'traffic barrel:center',
      );
      expect(frame([]), isEmpty);
    },
  );
  test('invalid frame age resets confirmed critical evidence', () {
    expect(confirm([object('Stairs')]), hasLength(1));
    expect(frame([object('Stairs')], age: double.nan), isEmpty);
    now = now.add(const Duration(milliseconds: 300));
    expect(frame([object('Stairs')]), isEmpty);
    now = now.add(const Duration(milliseconds: 300));
    final alerts = frame([object('Stairs')]);
    expect(alerts, hasLength(1));
    expect(alerts.single.priority, 3);
    expect(alerts.single.text, isNot(contains('метр')));
  });
  test('chair moves across direction boundary and disappears', () {
    frame([object('Chair', x: 20)]);
    now = now.add(const Duration(milliseconds: 300));
    expect(frame([object('Chair', x: 25)]).single.key, 'chair:left');
    now = now.add(const Duration(milliseconds: 300));
    expect(frame([object('Chair', x: 30)]).single.key, 'chair:center');
    expect(frame([]), isEmpty);
    now = now.add(const Duration(milliseconds: 300));
    expect(frame([object('Chair', x: 30)]), hasLength(1));
  });
  test(
    'latency anchors include first camera observation and confirmation wait',
    () {
      frame([object('Car')], age: 400);
      final firstResult = now;
      now = now.add(const Duration(milliseconds: 350));
      final alert = frame([object('Car')], age: 250).single;
      expect(alert.firstResultAt, firstResult);
      expect(
        alert.firstCameraAt,
        firstResult.subtract(const Duration(milliseconds: 400)),
      );
      expect(alert.confirmedAt, now);
      expect(alert.observedAt, now.subtract(const Duration(milliseconds: 250)));
    },
  );
  test('slow inference and camera pause invalidate temporal evidence', () {
    confirm([object('Car')]);
    now = now.add(const Duration(seconds: 3));
    expect(frame([object('Car')], age: 1700), isEmpty);
    now = now.add(const Duration(milliseconds: 300));
    expect(frame([object('Car')]), isEmpty);
    now = now.add(const Duration(milliseconds: 300));
    expect(frame([object('Car')]), hasLength(1));
  });
  // Centered box of linear [size] (percent of the frame), bottom at 90 %.
  Map<String, dynamic> sized(String name, double size) => {
    'class_name': name,
    'confidence': .9,
    'bbox': [50 - size / 2, 90 - size * 1.5, 50 + size / 2, 90.0],
  };
  List<SafetyAlert> track(String name, List<double> sizes) {
    var alerts = <SafetyAlert>[];
    for (final size in sizes) {
      alerts = frame([sized(name, size)]);
      now = now.add(const Duration(milliseconds: 300));
    }
    return alerts;
  }

  group('one staircase is one cooldown', () {
    const step = Duration(milliseconds: 300);
    List<SafetyAlert> stairs(double x, {double width = 10}) {
      now = now.add(step);
      frame([object('Stairs', x: x, width: width)]);
      now = now.add(step);
      return frame([object('Stairs', x: x, width: width)]);
    }

    test('a jumped box is a new track with the old cooldown', () {
      final first = stairs(37).single;
      final jumped = stairs(53).single; // no overlap: the tracker starts anew
      expect(jumped.key, isNot(first.key));
      expect(jumped.text, first.text);
      expect(jumped.cooldownKeys, first.cooldownKeys);
    });
    test('it survives missed results and a stale frame', () {
      final first = stairs(40).single;
      now = now.add(const Duration(seconds: 3));
      expect(frame([]), isEmpty);
      expect(frame([object('Stairs')], age: 1700), isEmpty);
      expect(stairs(40).single.cooldownKeys, first.cooldownKeys);
    });
    test('stairs seen again after the gap are announced as new', () {
      final first = stairs(40).single;
      now = now.add(SafetyService.sameStairsGap);
      expect(stairs(40).single.cooldownKeys, isNot(first.cooldownKeys));
    });
    test('the gap counts from the last sighting, not from the first', () {
      final first = stairs(40).single;
      for (var i = 0; i < 30; i++) {
        now = now.add(step);
        frame([object('Stairs', x: 40, width: 10)]);
      }
      expect(stairs(53).single.cooldownKeys, first.cooldownKeys);
    });
    test('another side is announced at once', () {
      final center = stairs(45).single, left = stairs(5).single;
      expect(left.text, 'Слева лестница');
      expect(left.cooldownKeys, isNot(center.cooldownKeys));
    });
    test('manholes stay separate hazards', () {
      List<SafetyAlert> manhole(double x) {
        now = now.add(step);
        frame([object('Manhole', x: x, width: 10)]);
        now = now.add(step);
        return frame([object('Manhole', x: x, width: 10)]);
      }

      final first = manhole(37).single;
      expect(manhole(53).single.cooldownKeys, isNot(first.cooldownKeys));
    });
    test('a measured danger within a metre is never held back', () {
      Map<String, dynamic> near(double x) => object('Stairs', x: x, width: 10)
        ..addAll({
          'distance_m': .8,
          'distance_reliable': true,
          'distance_confidence': .95,
          'distance_source': 'sensor_metric',
          'distance_age_ms': 0,
        });
      final first = confirm([near(37)], depth: true).single;
      now = now.add(step);
      final second = confirm([near(53)], depth: true).single;
      expect(first.priority, 4); // P0
      expect(second.cooldownKeys, isNot(first.cooldownKeys));
    });
  });

  test('a moved object is named on its new side at once', () {
    expect(confirm([object('Person', x: 23)]).single.text, 'Слева человек');
    now = now.add(const Duration(milliseconds: 300));
    final moved = frame([object('Person', x: 29)]).single;
    expect(moved.key, 'person:center');
    expect(moved.text, 'Впереди человек');
  });
  test('a group never keeps a side one of its members has left', () {
    List<dynamic> pair(double x) => [
      object('Person', x: 2, width: 12, confidence: .8),
      object('Person', x: x), // ranks first before and after the move
    ];
    expect(confirm(pair(23)).single.text, 'Слева несколько человек');
    now = now.add(const Duration(milliseconds: 300));
    expect(
      frame(pair(29)).single.text,
      'Впереди несколько человек, один по центру',
    );
  });
  test('steadily growing box is approaching, with a new identity', () {
    final steady = track('Person', [20, 20, 20]).single;
    expect(steady.approaching, isFalse);
    expect(steady.text, 'Впереди человек');
    final closer = track('Person', [22, 24.5, 27]).single;
    expect(closer.approaching, isTrue);
    expect(closer.text, 'Впереди человек, приближается');
    expect(closer.cooldownKey, '${steady.cooldownKey}:approaching');
    expect(closer.key, steady.key);
  });
  test('box jitter and receding objects are not approaching', () {
    final jitter = track('Car', [20, 21.6, 20, 21.6, 19, 21.6, 20]);
    expect(jitter.single.approaching, isFalse);
    service.reset();
    expect(track('Car', [30, 27, 24, 21, 19]).single.approaching, isFalse);
  });
  test('approach clears after the box stops growing', () {
    expect(track('Person', [20, 22, 24.5, 27]).single.approaching, isTrue);
    expect(
      track('Person', [27, 27, 27, 27, 27, 27]).single.approaching,
      isFalse,
    );
  });
  test(
    'approach needs several results; a short track is never approaching',
    () {
      expect(track('Person', [20, 30]).single.approaching, isFalse);
    },
  );

  group('evidence for checking a scene description', () {
    const window = Duration(milliseconds: 1500);
    test(
      'every class the decoder kept counts, below its warning threshold too',
      () {
        expect(service.recentClasses(window), isNull, reason: 'no frame yet');
        // Person at 0.12 is below its warning threshold: no track, but seen.
        frame([object('Person', confidence: .12), object('Bus', x: 70)]);
        expect(service.recentClasses(window), {'person', 'bus'});
        expect(service.confirmedObjects(), isEmpty);
      },
    );
    test(
      'classes fade out after the window; no frame at all means unknown',
      () {
        frame([object('Car')]);
        now = now.add(const Duration(milliseconds: 1000));
        frame([object('Dog')]);
        expect(service.recentClasses(window), {'car', 'dog'});
        now = now.add(const Duration(milliseconds: 600));
        expect(service.recentClasses(window), {'dog'});
        now = now.add(const Duration(milliseconds: 1000));
        expect(service.recentClasses(window), isNull);
      },
    );
    test('an empty frame is evidence of nothing, not missing evidence', () {
      frame([]);
      expect(service.recentClasses(window), isEmpty);
    });
    test('only detector classes with a valid box; reset forgets them', () {
      frame([
        {
          'class_name': 'unicorn',
          'confidence': .9,
          'bbox': [1.0, 1.0, 5.0, 5.0],
        },
        {
          'class_name': 'Teraffic Barrel',
          'confidence': .5,
          'bbox': [1.0, 1.0, 5.0, 5.0],
        },
        {
          'class_name': 'Bench',
          'confidence': .9,
          'bbox': [1.0, 1.0],
        },
        {
          'class_name': 'Chair',
          'confidence': 1.5,
          'bbox': [1.0, 1.0, 5.0, 5.0],
        },
      ]);
      expect(service.recentClasses(window), {'traffic barrel'});
      service.reset();
      expect(service.recentClasses(window), isNull);
    });
  });

  test('hints can be limited to confident boxes', () {
    confirm([object('Bench', x: 5, confidence: .4), object('Car', x: 75)]);
    expect(service.confirmedObjects().map((o) => o.$1).toSet(), {
      'bench',
      'car',
    });
    expect(service.confirmedObjects(minConfidence: .5), [('car', 'right')]);
    // The latest box decides: a car that became unsure is not a hint.
    now = now.add(const Duration(milliseconds: 300));
    frame([
      object('Bench', x: 5, confidence: .4),
      object('Car', x: 75, confidence: .3),
    ]);
    expect(service.confirmedObjects(minConfidence: .5), isEmpty);
  });

  group('brief warnings', () {
    setUp(() => service.detail = WarningDetail.brief);
    Map<String, dynamic> at(String name, double x) =>
        object(name, x: x, width: 10);

    test('detailed naming stays the default', () {
      service.detail = WarningDetail.detailed;
      expect(confirm([at('Bench', 5)]).single.text, 'Слева скамейка');
    });
    test('street objects are an obstacle, vehicles are transport', () {
      expect(confirm([at('Bench', 5)]).single.text, 'Слева препятствие');
      service.reset();
      expect(
        confirm([at('Electrical pole', 85)]).single.text,
        'Справа препятствие',
      );
      service.reset();
      expect(confirm([at('Bus', 45)]).single.text, 'Впереди транспорт');
    });
    test('a fall risk, people and dogs keep their names', () {
      for (final (name, spoken) in [
        ('Stairs', 'Впереди лестница'),
        ('Manhole', 'Впереди люк'),
        ('Person', 'Впереди человек'),
        ('Dog', 'Впереди собака'),
      ]) {
        service.reset();
        expect(confirm([at(name, 45)]).single.text, spoken, reason: name);
      }
    });
    test('every other warning class has a shared word', () {
      const named = {'stairs', 'manhole', 'person', 'dog'};
      for (final name in SafetyService.ruleClasses) {
        expect(
          SafetyService.briefGroup(name),
          named.contains(name) ? isNull : isIn(['obstacle', 'vehicle']),
          reason: name,
        );
      }
      expect(SafetyService.briefGroup('Teraffic barrel'), 'obstacle');
    });
    test('a mixed-up bin and electrical box on one side are one warning', () {
      final alerts = confirm([at('Dustbin', 2), at('Electrical box', 18)]);
      expect(alerts.single.text, 'Слева несколько препятствий');
      expect(alerts.single.key, 'obstacle:left');
      expect(alerts.single.identities, hasLength(2));
    });
    test('obstacles on different sides keep their sides', () {
      final alerts = confirm([at('Bench', 5), at('Tree', 80)]);
      expect(alerts.map((a) => a.text).toSet(), {
        'Слева препятствие',
        'Справа препятствие',
      });
    });
    test('several vehicles are still "транспорт"', () {
      expect(
        confirm([at('Car', 38), at('Truck', 52)]).single.text,
        'Впереди транспорт',
      );
    });
    test('a side group vibrates on its side', () {
      final alert = confirm([at('Electrical pole', 2), at('Traffic cone', 18)])
          .single;
      expect(alert.priority, 2);
      expect(HapticAlertService.patternFor(alert), HapticPattern.left);
    });
    test('requests still name the object', () {
      expect(SafetyService.spokenName('Bench'), 'скамейка');
      confirm([at('Bench', 5), at('Dustbin', 85), at('Electrical box', 70)]);
      expect(service.confirmedObjects().toSet(), {
        ('bench', 'left'),
        ('dustbin', 'right'),
        ('electrical box', 'right'),
      });
      // "Что впереди" reads the scene description.
      final scene = service.describeScene();
      expect(scene, contains('Слева скамейка'));
      expect(scene, contains('Справа мусорный бак, электрический шкаф'));
      expect(scene, isNot(contains('препятстви')));
    });
    test('switching takes effect on the next result', () {
      service.detail = WarningDetail.detailed;
      expect(confirm([at('Chair', 45)]).single.text, 'Впереди стул');
      service.detail = WarningDetail.brief;
      now = now.add(const Duration(milliseconds: 300));
      expect(frame([at('Chair', 45)]).single.text, 'Впереди препятствие');
    });
  });
}
