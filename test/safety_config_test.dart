import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:fake_async/fake_async.dart';
import 'package:flutter/foundation.dart' show TargetPlatform;
import 'package:flutter_test/flutter_test.dart';
import 'package:geolocator/geolocator.dart' show AndroidSettings;
import 'package:navisense/core/safety_config.dart';
import 'package:navisense/services/geo_context/geo_experiment_log.dart';
import 'package:navisense/services/geo_context/geo_zone_service.dart';
import 'package:navisense/services/navigation/geo.dart';
import 'package:navisense/services/navigation/location_source.dart';
import 'package:navisense/services/navigation/route_guide.dart';
import 'package:navisense/services/safety_tts_service.dart';
import 'package:navisense/services/smart_scene_analyzer.dart';
import 'package:navisense/services/yolo_postprocessor.dart';

void main() {
  final json = jsonDecode(
    File(SafetyConfig.assetPath).readAsStringSync(),
  ) as Map<String, dynamic>;
  final config = SafetyConfig.current;

  group('one threshold file for the app and the scripts', () {
    test('loads the real file, not the fallback', () {
      expect(config.fallback, isFalse);
      expect(config.modelSha256, hasLength(64));
    });

    test('21 warning classes, exactly the classes with a rule', () {
      expect(
        config.classThresholds.keys.toSet(),
        SafetyService.ruleClasses.toSet(),
      );
      expect(config.classThresholds, hasLength(21));
      for (final value in config.classThresholds.values) {
        expect(value, inInclusiveRange(config.decodeConfidence, 1));
      }
    });

    test('decoder constants match the file', () {
      final decode = json['decode'] as Map;
      expect(YoloPostprocessor.confidenceThreshold, decode['confidence']);
      expect(YoloPostprocessor.iouThreshold, decode['nms_iou']);
      expect(YoloPostprocessor.maxDetections, decode['max_detections']);
      expect(config.decodeConfidence, .10);
    });

    test('VLM hint and evidence settings come from the file', () {
      final vlm = json['vlm'] as Map;
      expect(config.vlmHintMinConfidence, vlm['hint_min_confidence']);
      // 0.49: the 288x416 INT8 model has a confidence level at 0.4988.
      expect(config.vlmHintMinConfidence, .49);
      expect(
        config.vlmEvidenceWindow,
        Duration(milliseconds: vlm['evidence_window_ms'] as int),
      );
      // The evidence window is the safety loop's own frame gap.
      expect(config.vlmEvidenceWindow, SafetyService.maxFrameGap);
      // An older file without the section keeps the defaults.
      final older = Map<String, dynamic>.of(json)..remove('vlm');
      final parsed = SafetyConfig.fromJson(older);
      expect(parsed.vlmHintMinConfidence, .5);
      expect(parsed.vlmEvidenceWindow, const Duration(milliseconds: 1500));
    });

    test('safety loop constants mirrored for the replay tool match', () {
      final loop = json['safety_loop'] as Map;
      expect(loop['confirmation_frames'], SafetyService.confirmationFrames);
      expect(
        loop['min_confirmation_ms'],
        SafetyService.minConfirmationTime.inMilliseconds,
      );
      expect(
        loop['max_frame_gap_ms'],
        SafetyService.maxFrameGap.inMilliseconds,
      );
      expect(
        loop['max_missed_unconfirmed'],
        SafetyService.maxMissedUnconfirmed,
      );
      expect(loop['max_missed_confirmed'], SafetyService.maxMissedConfirmed);
      expect(
        loop['same_stairs_gap_ms'],
        SafetyService.sameStairsGap.inMilliseconds,
      );
      final analyzer = SmartSceneAnalyzer();
      expect(loop['side_left'], analyzer.leftBoundary);
      expect(loop['side_right'], analyzer.rightBoundary);
      expect(loop['side_hysteresis'], analyzer.hysteresis);
      final cooldown = loop['cooldown_s'] as Map;
      for (final (label, value) in [
        ('P0', 4),
        ('P1', 3),
        ('P2', 2),
        ('P3', 1),
      ]) {
        expect(
          cooldown[label],
          SafetyTtsService.cooldownFor(value).inSeconds,
          reason: label,
        );
      }
    });

    test('the geo table matches the technical specification', () {
      final geo = config.geo;
      expect(geo.radiusM, 30);
      expect(geo.delta, .10);
      expect(geo.zonePriority, [
        GeoZone.crossing,
        GeoZone.roadway,
        GeoZone.stop,
        GeoZone.entrance,
        GeoZone.other,
      ]);
      const vehicles = {'car', 'bus', 'truck', 'motorcycle', 'bike'};
      expect(geo.lowered[GeoZone.roadway], vehicles);
      expect(geo.lowered[GeoZone.crossing], {...vehicles, 'person'});
      expect(geo.lowered[GeoZone.stop], {...vehicles, 'person'});
      expect(geo.lowered[GeoZone.entrance], {
        'stairs',
        'guard rail',
        'electrical pole',
      });
      expect(geo.lowered[GeoZone.other] ?? const <String>{}, isEmpty);
    });

    test('tau(c, z) never drops below the decode floor', () {
      for (final zone in GeoZone.values) {
        for (final name in config.classThresholds.keys) {
          final t = config.threshold(
            name,
            zone: zone,
            mode: ThresholdMode.geo,
          )!;
          expect(t, greaterThanOrEqualTo(config.decodeConfidence));
          expect(t, lessThanOrEqualTo(config.baseThreshold(name)!));
        }
      }
    });

    test('geo.strategy switches threshold lowering and early confirmation', () {
      SafetyConfig withStrategy(String? strategy) {
        final json = jsonDecode(
          File(SafetyConfig.assetPath).readAsStringSync(),
        ) as Map<String, dynamic>;
        final geo = json['geo'] as Map<String, dynamic>;
        if (strategy == null) {
          geo.remove('strategy');
        } else {
          geo['strategy'] = strategy;
        }
        return SafetyConfig.fromJson(json);
      }

      expect(config.geo.strategy, GeoStrategy.threshold);
      expect(withStrategy(null).geo.strategy, GeoStrategy.threshold);
      expect(() => withStrategy('faster'), throwsFormatException);
      final threshold = withStrategy('threshold');
      final confirm = withStrategy('confirm');
      expect(
        threshold.threshold(
          'bus',
          zone: GeoZone.roadway,
          mode: ThresholdMode.geo,
        ),
        closeTo(.15, 1e-9), // .25 - .10
      );
      expect(
        confirm.threshold(
          'bus',
          zone: GeoZone.roadway,
          mode: ThresholdMode.geo,
        ),
        .25,
      );
      expect(
        confirm.fastConfirm(
          'car',
          zone: GeoZone.roadway,
          mode: ThresholdMode.geo,
        ),
        isTrue,
      );
      expect(
        confirm.fastConfirm(
          'car',
          zone: GeoZone.other,
          mode: ThresholdMode.geo,
        ),
        isFalse,
      );
      expect(
        confirm.fastConfirm(
          'car',
          zone: GeoZone.roadway,
          mode: ThresholdMode.geo,
          serverModel: true,
        ),
        isFalse,
      );
      expect(
        threshold.fastConfirm(
          'car',
          zone: GeoZone.roadway,
          mode: ThresholdMode.geo,
        ),
        isFalse,
      );
      expect(confirm.geo.zoneConfirmationFrames, 1);
    });
  });

  group('zone classification', () {
    final geo = config.geo;
    const here = LatLng(43.2380, 76.9450);
    // ~1.11 m per 0.00001 deg of latitude.
    LatLng north(double m) => LatLng(here.lat + m / 111195, here.lon);

    test('nearest zone within 30 m, by priority', () {
      final road = ZoneFeature(GeoZone.roadway, [
        LatLng(north(20).lat, here.lon - .001),
        LatLng(north(20).lat, here.lon + .001),
      ]);
      final stop = ZoneFeature(GeoZone.stop, [north(10)]);
      final crossing = ZoneFeature(GeoZone.crossing, [north(29)]);
      final far = ZoneFeature(GeoZone.crossing, [north(31)]);
      expect(classifyZone(here, [stop], geo).zone, GeoZone.stop);
      expect(classifyZone(here, [stop, road], geo).zone, GeoZone.roadway);
      final result = classifyZone(here, [stop, road, crossing], geo);
      expect(result.zone, GeoZone.crossing);
      expect(result.distanceM, closeTo(29, .5));
      expect(classifyZone(here, [far], geo).zone, GeoZone.other);
      expect(classifyZone(here, const [], geo).zone, GeoZone.other);
    });

    test('features parse from GeoJSON order and bad ones are skipped', () {
      final point = ZoneFeature.fromJson({
        'zone': 'stop',
        'source': '2gis',
        'geometry': {
          'type': 'Point',
          'coordinates': [76.945, 43.238],
        },
      })!;
      expect(point.points.single.lat, 43.238);
      expect(point.source, '2gis');
      final line = ZoneFeature.fromJson({
        'zone': 'roadway',
        'geometry': {
          'type': 'LineString',
          'coordinates': [
            [76.94, 43.23],
            [76.95, 43.23],
          ],
        },
      })!;
      expect(line.points, hasLength(2));
      for (final bad in [
        null,
        {'zone': 'other', 'geometry': point},
        {
          'zone': 'lake',
          'geometry': {
            'type': 'Point',
            'coordinates': [76, 43],
          },
        },
        {
          'zone': 'stop',
          'geometry': {
            'type': 'Point',
            'coordinates': [400, 43],
          },
        },
      ]) {
        expect(ZoneFeature.fromJson(bad), isNull);
      }
    });
  });

  group('GeoZoneService', () {
    const here = LatLng(43.2380, 76.9450);
    Map<String, dynamic> stopResponse() => {
      'features': [
        {
          'zone': 'stop',
          'source': '2gis',
          'geometry': {
            'type': 'Point',
            'coordinates': [here.lon, here.lat + 10 / 111195],
          },
        },
      ],
    };

    test('queries every 5 s, logs each response, and falls back to other', () {
      fakeAsync((async) {
        final fetcher = _FakeFetcher(stopResponse);
        final location = _FakeLocation();
        final records = <Map<String, Object?>>[];
        final service = GeoZoneService(
          location: location,
          fetcher: fetcher,
          clock: () => DateTime(2026).add(async.elapsed),
          onResponse: records.add,
        );
        expect(service.estimate().reason, ZoneReason.off);
        unawaited(service.start());
        async.flushMicrotasks();
        expect(fetcher.calls, 1);
        expect(fetcher.lastRadius, 60); // R 30 + margin 30
        expect(service.estimate().zone, GeoZone.stop);
        expect(records.single['ok'], isTrue);

        async.elapse(const Duration(seconds: 4));
        location.emit(const LocationFix(here, accuracy: 5));
        async.flushMicrotasks();
        expect(fetcher.calls, 1, reason: 'not due yet');
        async.elapse(const Duration(seconds: 1));
        expect(fetcher.calls, 2);

        // A move of more than 10 m queries at once.
        location.emit(
          LocationFix(LatLng(here.lat + 15 / 111195, here.lon), accuracy: 5),
        );
        async.flushMicrotasks();
        expect(fetcher.calls, 3);

        // Network down: the old data ages out, the zone becomes "other".
        fetcher.fail = true;
        for (var i = 0; i < 40; i++) {
          async.elapse(const Duration(seconds: 1));
          location.emit(const LocationFix(here, accuracy: 5));
        }
        final estimate = service.estimate();
        expect(estimate.zone, GeoZone.other);
        expect(estimate.reason, ZoneReason.dataStale);
        expect(records.last['ok'], isFalse);

        // Poor GPS accuracy -> other.
        fetcher.fail = false;
        async.elapse(const Duration(seconds: 5));
        expect(service.estimate().zone, GeoZone.stop);
        location.emit(const LocationFix(here, accuracy: 80));
        expect(service.estimate().reason, ZoneReason.gpsInaccurate);

        // No fix for longer than 10 s -> other.
        location.emit(const LocationFix(here, accuracy: 5));
        async.elapse(const Duration(seconds: 11));
        expect(service.estimate().reason, ZoneReason.gpsStale);
        unawaited(service.stop());
        async.flushMicrotasks();
        expect(service.estimate(), ZoneEstimate.off);
      });
    });

    test('without location permission the zone is other', () async {
      final service = GeoZoneService(
        location: _FakeLocation(denied: true),
        fetcher: _FakeFetcher(stopResponse),
      );
      await service.start();
      expect(service.estimate().zone, GeoZone.other);
      expect(service.estimate().reason, ZoneReason.noGps);
      await service.stop();
    });

    // Field log 2026-12-09: with the route-guidance source (3 m distance
    // filter, Android's 5 s default interval) 58 of 172 frames of a slow
    // walk had no fix for over 10 s and lost the zone.
    test('zone GPS keeps reporting while the user stands still', () {
      final android = GeolocatorLocationSource.continuous(
        platform: TargetPlatform.android,
      ).settings;
      expect(android, isA<AndroidSettings>());
      expect(android.distanceFilter, 0);
      final interval = (android as AndroidSettings).intervalDuration!;
      expect(
        interval * 3 <= config.geo.maxFixAge,
        isTrue,
        reason: 'at least three fixes before one counts as stale',
      );
      final ios = GeolocatorLocationSource.continuous(
        platform: TargetPlatform.iOS,
      ).settings;
      expect(ios.distanceFilter, 0);
      expect(
        GeolocatorLocationSource().settings.distanceFilter,
        3,
        reason: 'route guidance is unchanged',
      );
    });
  });

  test(
    'experiment log writes frame, speech and zone records as JSONL',
    () async {
      final dir = await Directory.systemTemp.createTemp('geo-log-test');
      addTearDown(() => dir.delete(recursive: true));
      final log = await GeoExperimentLog.open(directory: dir);
      log.session(mode: ThresholdMode.geo, source: 'offline');
      const zone = ZoneEstimate(
        zone: GeoZone.roadway,
        reason: ZoneReason.map,
        position: LatLng(43.238, 76.945),
        accuracyM: 4,
        fixAgeMs: 300,
        dataAgeMs: 1200,
        distanceM: 12.34,
      );
      final alert = SafetyAlert(
        key: 'truck:center',
        text: 'Впереди грузовик',
        priority: 3,
        observedAt: DateTime(2026),
        frameSeq: 7,
        evidence: const [
          AlertEvidence(
            className: 'truck',
            confidence: .1534,
            threshold: .10,
            trackId: 3,
            side: 'center',
          ),
        ],
      );
      log.frame(
        seq: 7,
        mode: ThresholdMode.geo,
        zone: zone,
        source: 'offline',
        detections: [
          {
            'class_name': 'Truck',
            'confidence': .1534,
            'bbox': [10.04, 20, 110, 220],
          },
          {
            'class_name': 'Road',
            'confidence': .9,
            'bbox': [0, 300, 480, 640],
          },
        ],
        imageWidth: 480,
        imageHeight: 640,
        frameAgeMs: 210.44,
        alerts: [alert],
      );
      log.speech(
        alert,
        timing: const {'confirmed_to_start_ms': 260.5, 'handoff_ms': 0.4},
      );
      log.zones({'ok': true, 'response': stopResponseSample});
      await log.close();
      final lines = log.file
          .readAsLinesSync()
          .map((l) => jsonDecode(l) as Map<String, dynamic>)
          .toList();
      expect(lines.map((l) => l['type']), [
        'session',
        'frame',
        'speech',
        'zones',
      ]);
      final frame = lines[1];
      expect(frame['seq'], 7);
      expect(frame['zone'], 'roadway');
      expect(frame['mode'], 'geo');
      expect(frame['lat'], 43.238);
      expect(frame['gps_accuracy_m'], 4);
      final truck = (frame['detections'] as List).first as Map;
      expect(truck['c'], 'Truck');
      expect(truck['thr'], .10);
      expect(truck['b'], [10.04, 20.0, 110.0, 220.0]); // 2 decimals for parity
      expect(((frame['detections'] as List)[1] as Map)['thr'], isNull);
      final speech = lines[2];
      expect(speech['frame_seq'], 7);
      expect(((speech['evidence'] as List).single as Map)['thr'], .10);
      expect(speech['confirmed_to_start_ms'], 260.5);
      expect(speech['handoff_ms'], .4);
      expect(lines.every((l) => l['t'] is int && l['mono_ms'] is int), isTrue);
    },
  );
}

const stopResponseSample = {'features': <Object>[], 'sources': {}};

class _FakeFetcher implements ZoneFetcher {
  _FakeFetcher(this.response);
  final Map<String, dynamic> Function() response;
  int calls = 0;
  double? lastRadius;
  bool fail = false;

  @override
  Future<Map<String, dynamic>> fetch(LatLng center, double radiusM) async {
    calls++;
    lastRadius = radiusM;
    if (fail) throw StateError('offline');
    return response();
  }
}

class _FakeLocation implements LocationSource {
  _FakeLocation({this.denied = false});
  final bool denied;
  final _controller = StreamController<LocationFix>.broadcast(sync: true);

  void emit(LocationFix fix) => _controller.add(fix);

  @override
  Future<LocationFix> current() async {
    if (denied) throw StateError('denied');
    return const LocationFix(LatLng(43.2380, 76.9450), accuracy: 5);
  }

  @override
  Stream<LocationFix> fixes() =>
      denied ? const Stream.empty() : _controller.stream;
}
