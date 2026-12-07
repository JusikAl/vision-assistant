import 'package:flutter_test/flutter_test.dart';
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
          object('Person', confidence: .24),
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
    // Common obstacles are warned from the decoder floor up; guard rails need
    // more; rare classes keep the default.
    expect(SafetyService.minConfidence('Person'), .25);
    expect(SafetyService.minConfidence('stairs'), .25);
    expect(SafetyService.minConfidence('guard rail'), .35);
    expect(SafetyService.minConfidence('dog'), .60);
    expect(SafetyService.minConfidence('fire hydrant'), .55);
    expect(
      confirm([object('Person', confidence: .3)]).single.key,
      'person:center',
    );
    now = now.add(const Duration(seconds: 5));
    expect(confirm([object('Guard rail', confidence: .3)]), isEmpty);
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
}
