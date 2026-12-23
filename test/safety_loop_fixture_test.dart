// Records what the real SafetyService (+ SmartSceneAnalyzer) says on a
// scripted sequence, for the Python port in tool/safety_loop.py:
// tool/test_safety_loop.py replays the same frames and must produce exactly
// the same alerts. Regenerate after changing the safety loop:
//   UPDATE_FIXTURES=1 flutter test test/safety_loop_fixture_test.dart
import 'dart:convert';
import 'dart:io';
import 'dart:math' as math;

import 'package:flutter_test/flutter_test.dart';
import 'package:navisense/core/safety_config.dart';
import 'package:navisense/services/safety_service.dart';

const _path = 'test/fixtures/safety_loop_replay.json';
const _width = 720, _height = 1280;

/// Deterministic scripted scene: people crossing, cars and a bus near the
/// threshold, approaching stairs, groups, flicker, a long gap and a stale
/// frame, while the zone changes from "other" to roadway, crossing, stop and
/// entrance. The walking person and the bus are weak all the time except for
/// one confident frame each: before it they are followed silently, after it
/// the weak frames are announced too (safety_loop.speech_min_confidence).
List<Map<String, Object?>> _frames() {
  var seed = 20261208;
  double random() {
    seed = (seed * 1103515245 + 12345) & 0x7fffffff;
    return seed / 0x7fffffff;
  }

  double r(double v, [int digits = 1]) =>
      double.parse(v.toStringAsFixed(digits));
  Map<String, Object?> box(
    String name,
    double cx,
    double cy,
    double w,
    double h,
    double p,
  ) {
    final x1 = (cx - w / 2) * _width, x2 = (cx + w / 2) * _width;
    final y1 = (cy - h / 2) * _height, y2 = (cy + h / 2) * _height;
    return {
      'class_name': name,
      'confidence': r(p.clamp(0.0, 1.0), 4),
      'bbox': [
        r(math.max(0, x1)),
        r(math.max(0, y1)),
        r(math.min(_width.toDouble(), x2)),
        r(math.min(_height.toDouble(), y2)),
      ],
    };
  }

  const zones = ['other', 'roadway', 'crossing', 'stop', 'entrance', 'other'];
  final frames = <Map<String, Object?>>[];
  var t = 1_000_000;
  for (var i = 0; i < 240; i++) {
    t += 200000 + (random() * 120000).round();
    if (i == 150) t += 1_600_000; // a gap longer than the 1500 ms evidence age
    final age = i == 90 ? 1600.0 : r(140 + random() * 260);
    final s = i / 240;
    final detections = <Map<String, Object?>>[
      // A person walks from the left into the centre, confidence near 0.15.
      if (i % 7 != 3)
        box(
          'person',
          0.15 + 0.5 * s,
          0.55,
          0.12,
          0.35,
          math.max(0.11 + 0.25 * random(), i == 20 ? 0.55 : 0),
        ),
      // A car on the right, weak.
      if (i > 20 && i < 140)
        box('car', 0.8, 0.5, 0.25, 0.18, 0.08 + 0.3 * random()),
      // A bus mostly between its uniform (0.25) and roadway (0.15) thresholds: a
      // class whose threshold is above the decoder floor, so the zone lowers it.
      if (i > 30 && i < 120)
        box(
          'bus',
          0.7,
          0.45,
          0.3,
          0.25,
          math.max(0.12 + 0.18 * random(), i == 54 ? 0.55 : 0),
        ),
      // Stairs straight ahead, growing: approaching.
      if (i > 60 && i < 110)
        box(
          'stairs',
          0.5,
          0.75,
          0.12 + 0.015 * (i - 60),
          0.06 + 0.008 * (i - 60),
          0.3 + 0.5 * random(),
        ),
      // Three people on the left: a group.
      if (i > 100 && i < 170)
        for (var k = 0; k < 3; k++)
          box('person', 0.08 + 0.09 * k, 0.5, 0.07, 0.3, 0.4 + 0.4 * random()),
      // Bench and tree on the right (one "obstacle" group in brief mode).
      if (i > 120 && i < 200) ...[
        box('bench', 0.85, 0.7, 0.2, 0.12, 0.3 + 0.5 * random()),
        box('tree', 0.9, 0.4, 0.15, 0.5, 0.25 + 0.5 * random()),
      ],
      // The model's spelling of a traffic barrel, flickering.
      if (i > 180 && i < 230 && i % 3 != 0)
        box('Teraffic Barrel', 0.45, 0.6, 0.1, 0.15, 0.3 + 0.4 * random()),
      // One staircase whose box jumps too far for the tracker, with a pause
      // longer than SafetyService.sameStairsGap near the end.
      if (i >= 202 && i < 216 || i >= 236)
        box('stairs', i ~/ 4 % 2 == 0 ? 0.44 : 0.57, 0.8, 0.1, 0.2, 0.8),
      // A dog (alone in its class, so never a group wording) steps from the
      // left into the centre on one track: the new side is named at once.
      if (i >= 205 && i < 225)
        box('dog', 0.2 + 0.015 * (i - 205), 0.3, 0.2, 0.4, 0.9),
      // A context class never warns.
      box('road', 0.5, 0.85, 1.0, 0.3, 0.9),
    ];
    frames.add({
      'seq': i,
      't_us': t,
      'frame_age_ms': age,
      'zone': zones[(i ~/ 40).clamp(0, zones.length - 1)],
      'detections': detections,
    });
  }
  return frames;
}

/// The project config with another geo.strategy (the one flag).
SafetyConfig _withStrategy(GeoStrategy strategy) {
  final json = jsonDecode(
    File(SafetyConfig.assetPath).readAsStringSync(),
  ) as Map<String, dynamic>;
  (json['geo'] as Map<String, dynamic>)['strategy'] = strategy.name;
  return SafetyConfig.fromJson(json);
}

List<List<Map<String, Object?>>> _run(
  List<Map<String, Object?>> frames,
  ThresholdMode mode,
  WarningDetail detail, [
  GeoStrategy strategy = GeoStrategy.threshold,
]) {
  final saved = SafetyConfig.current;
  SafetyConfig.current = _withStrategy(strategy);
  try {
    return _runWith(frames, mode, detail);
  } finally {
    SafetyConfig.current = saved;
  }
}

List<List<Map<String, Object?>>> _runWith(
  List<Map<String, Object?>> frames,
  ThresholdMode mode,
  WarningDetail detail,
) {
  var now = DateTime.fromMicrosecondsSinceEpoch(0, isUtc: true);
  final service = SafetyService(clock: () => now)..detail = detail;
  return [
    for (final frame in frames)
      () {
        now = DateTime.fromMicrosecondsSinceEpoch(
          frame['t_us'] as int,
          isUtc: true,
        );
        final alerts = service.evaluate(
          detections: frame['detections'] as List,
          imageWidth: _width,
          imageHeight: _height,
          frameAgeMs: frame['frame_age_ms'] as double,
          geo: GeoContext(zone: GeoZone.parse(frame['zone']), mode: mode),
          frameSeq: frame['seq'] as int,
        );
        return [
          for (final a in alerts)
            {
              'key': a.key,
              'text': a.text,
              'priority': a.priority,
              'approaching': a.approaching,
              'evidence': [for (final e in a.evidence) e.toJson()],
              'cooldown_keys': a.cooldownKeys,
            },
        ];
      }(),
  ];
}

void main() {
  test('safety loop fixture for the Python replay port is current', () {
    final frames = _frames();
    final runs = [
      for (final (mode, detail, strategy) in [
        (ThresholdMode.uniform, WarningDetail.detailed, GeoStrategy.threshold),
        (ThresholdMode.geo, WarningDetail.detailed, GeoStrategy.threshold),
        (ThresholdMode.geo, WarningDetail.brief, GeoStrategy.threshold),
        (ThresholdMode.geo, WarningDetail.detailed, GeoStrategy.confirm),
      ])
        {
          'mode': mode.jsonName,
          'detail': detail.name,
          'strategy': strategy.name,
          'alerts': _run(frames, mode, detail, strategy),
        },
    ];
    final fixture = {
      '_comment':
          'Written by test/safety_loop_fixture_test.dart from the Dart '
          'SafetyService; tool/test_safety_loop.py checks the Python port '
          'against it. Regenerate: UPDATE_FIXTURES=1 flutter test '
          'test/safety_loop_fixture_test.dart',
      'config_sha_classes': SafetyConfig.current.classThresholds,
      'image': [_width, _height],
      'frames': frames,
      'runs': runs,
    };
    // One frame or run per line keeps diffs readable.
    final text = StringBuffer('{\n');
    final entries = fixture.entries.toList();
    for (var i = 0; i < entries.length; i++) {
      final e = entries[i];
      final value = e.value;
      if (value is List && (e.key == 'frames' || e.key == 'runs')) {
        text.writeln('  ${jsonEncode(e.key)}: [');
        for (var k = 0; k < value.length; k++) {
          text.writeln(
            '    ${jsonEncode(value[k])}${k < value.length - 1 ? ',' : ''}',
          );
        }
        text.write('  ]');
      } else {
        text.write('  ${jsonEncode(e.key)}: ${jsonEncode(value)}');
      }
      text.writeln(i < entries.length - 1 ? ',' : '');
    }
    text.writeln('}');
    final file = File(_path);
    if (Platform.environment['UPDATE_FIXTURES'] == '1' || !file.existsSync()) {
      file.writeAsStringSync(text.toString());
    }
    expect(
      jsonDecode(file.readAsStringSync()),
      jsonDecode(text.toString()),
      reason: 'Dart safety loop changed: regenerate $_path',
    );
    // The scripted scene exercises what the port must get right.
    final uniform = runs[0]['alerts'] as List<List<Map<String, Object?>>>;
    final geo = runs[1]['alerts'] as List<List<Map<String, Object?>>>;
    final brief = runs[2]['alerts'] as List<List<Map<String, Object?>>>;
    final confirm = runs[3]['alerts'] as List<List<Map<String, Object?>>>;
    // One-frame confirmation of a dangerous pair warns no later than the
    // uniform mode and never about a box below tau(c).
    int firstFrame(List<List<Map<String, Object?>>> run, String prefix) =>
        run.indexWhere(
          (f) => f.any((a) => (a['key'] as String).startsWith(prefix)),
        );
    for (final prefix in ['bus', 'person']) {
      final early = firstFrame(confirm, prefix),
          late = firstFrame(uniform, prefix);
      expect(early, isNot(-1));
      expect(early, lessThanOrEqualTo(late == -1 ? 1 << 30 : late));
    }
    for (final frame in confirm) {
      for (final a in frame) {
        for (final e in a['evidence'] as List) {
          final ev = e as Map<String, Object?>;
          expect(
            (ev['p'] as num) >=
                (SafetyConfig.current.baseThreshold(ev['c'] as String) ?? 1),
            isTrue,
          );
        }
      }
    }
    Iterable<String> keys(List<List<Map<String, Object?>>> run) =>
        run.expand((f) => f).map((a) => a['key'] as String);
    expect(keys(uniform).toSet().length, greaterThan(5));
    expect(keys(geo).where((k) => k.startsWith('bus')), isNotEmpty);
    expect(
      keys(geo).where((k) => k.startsWith('bus')).length,
      greaterThan(keys(uniform).where((k) => k.startsWith('bus')).length),
    );
    expect(
      uniform.expand((f) => f).any((a) => a['approaching'] == true),
      isTrue,
    );
    expect(keys(uniform).any((k) => k.endsWith(':group')), isTrue);
    expect(keys(brief).any((k) => k.startsWith('obstacle:')), isTrue);
    expect(keys(uniform).any((k) => k.startsWith('traffic barrel')), isTrue);
    for (final a in uniform.expand((f) => f)) {
      final key = a['key'] as String;
      if (!key.startsWith('dog:')) continue;
      expect(
        a['text'],
        startsWith(key.endsWith(':left') ? 'Слева' : 'Впереди'),
      );
    }
    expect(keys(uniform).toSet(), containsAll(['dog:left', 'dog:center']));
    // Jumping stairs: several tracks, one cooldown identity per sighting.
    final late = uniform
        .skip(200)
        .expand((f) => f)
        .where((a) => (a['key'] as String).startsWith('stairs'));
    final identities = late.expand((a) => a['cooldown_keys'] as List).toSet();
    expect(late.map((a) => a['key']).toSet().length, greaterThan(2));
    expect(identities.length, 2);
  });
}
