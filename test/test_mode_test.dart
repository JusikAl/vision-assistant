// The field-test mode (lib/services/test_session): files, times, voice rows.
// It also writes test/fixtures/test_session/, a session made by the app's own
// code, for tool/test_replay_geocontext.py and tool/test_voice_stats.py:
//   UPDATE_FIXTURES=1 flutter test test/test_mode_test.dart
import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:camera/camera.dart' show CameraImage;
import 'package:camera_android_camerax/camera_android_camerax.dart'
    show sampledFrameFormat;
import 'package:flutter/services.dart' show CachingAssetBundle;
import 'package:flutter_test/flutter_test.dart';
import 'package:navisense/core/safety_config.dart';
import 'package:navisense/services/geo_context/geo_zone_service.dart';
import 'package:navisense/services/navigation/geo.dart';
import 'package:navisense/services/navigation/location_source.dart';
import 'package:navisense/services/navigation/route_guide.dart'
    show LocationFix;
import 'package:navisense/services/safety_service.dart';
import 'package:navisense/services/safety_tts_service.dart' show SpeechTrace;
import 'package:navisense/services/test_session/boot_clock.dart';
import 'package:navisense/services/test_session/csv.dart';
import 'package:navisense/services/test_session/saved_map_zones.dart';
import 'package:navisense/services/test_session/test_mode.dart';
import 'package:navisense/services/test_session/test_platform.dart';
import 'package:navisense/services/test_session/test_session.dart';
import 'package:navisense/services/test_session/voice_command_log.dart';

class FakePlatform extends TestPlatform {
  FakePlatform(this.base, {this.enabled = false});
  final Directory base;
  bool enabled;
  int calls = 0;
  final shared = <String>[];
  bool failScreenshot = false;

  @override
  Future<bool> readEnabled() async => enabled;
  @override
  Future<void> writeEnabled(bool value) async => enabled = value;
  @override
  Future<Directory> directory() async {
    calls++;
    return base;
  }

  @override
  Future<Map<String, Object?>> metadata() async => {
    'app_version': '0.0.0-test',
    'model': 'test',
  };
  @override
  Future<void> saveFrame({
    required String path,
    required Uint8List nv21,
    required int width,
    required int height,
    required int stride,
    required int rotation,
    required int quality,
  }) async => calls++;
  @override
  Future<void> screenshot(String path) async {
    if (failScreenshot) throw StateError('PixelCopy 3');
    await File(path).writeAsString('png');
  }

  @override
  Future<void> share(String directory) async => shared.add(directory);
}

/// Boot clock and wall clock moving together.
class FakeTime {
  FakeTime([this.ms = 500000]);
  int ms;
  static final start = DateTime.utc(2026, 12, 14, 5);
  DateTime wall() => start.add(Duration(milliseconds: ms - 500000));
}

List<List<String>> readCsv(String text) {
  final rows = <List<String>>[];
  var row = <String>[], cell = StringBuffer(), quoted = false;
  for (var i = 0; i < text.length; i++) {
    final c = text[i];
    if (quoted) {
      if (c == '"' && i + 1 < text.length && text[i + 1] == '"') {
        cell.write('"');
        i++;
      } else if (c == '"') {
        quoted = false;
      } else {
        cell.write(c);
      }
    } else if (c == '"') {
      quoted = true;
    } else if (c == ',' || c == '\n') {
      row.add('$cell');
      cell = StringBuffer();
      if (c == '\n') {
        rows.add(row);
        row = [];
      }
    } else {
      cell.write(c);
    }
  }
  return rows;
}

List<Map<String, String>> table(Directory session, String name) {
  final rows = readCsv(File('${session.path}/$name').readAsStringSync());
  return [for (final row in rows.skip(1)) Map.fromIterables(rows.first, row)];
}

ZoneEstimate at(GeoZone zone) => ZoneEstimate(
  zone: zone,
  reason: ZoneReason.map,
  position: const LatLng(10, 20),
  accuracyM: 5,
  fixAgeMs: 400,
  dataAgeMs: 3000,
);

void main() {
  late Directory base;
  late FakeTime time;
  late FakePlatform platform;
  late TestMode mode;

  setUp(() {
    base = Directory.systemTemp.createTempSync('test_mode');
    time = FakeTime();
    platform = FakePlatform(base);
    mode = TestMode(
      platform: platform,
      clock: BootClock.fake(() => time.ms),
      wall: time.wall,
    );
  });
  tearDown(() async {
    await mode.session?.close();
    mode.dispose();
    // Windows keeps a directory busy for a moment after its files close.
    for (var i = 0; i < 20 && base.existsSync(); i++) {
      try {
        base.deleteSync(recursive: true);
      } on FileSystemException {
        await Future<void>.delayed(const Duration(milliseconds: 50));
      }
    }
  });

  void start([ThresholdMode threshold = ThresholdMode.uniform]) =>
      mode.beginRun(mode: threshold, detail: 'brief', savedMap: true);

  test('CSV cells: empty for null, 0/1 for flags, quotes only when needed', () {
    expect(
      csvLine([1, null, true, 'что впереди', 'a,b', 'c "d"', 'e\nf']),
      '1,,1,что впереди,"a,b","c ""d""","e\nf"',
    );
  });

  test('off by default: nothing is created, written or sent', () async {
    await mode.load();
    expect(mode.enabled, isFalse);
    start();
    mode
      ..frameStarts(1, at(GeoZone.crossing))
      ..frame(
        detections: const [],
        imageWidth: 720,
        imageHeight: 1280,
        frameAgeMs: 100,
      )
      ..track(false, 'car', 1, .1, .5)
      ..voiceBegin(fromWake: true)
      ..voiceFinish()
      ..markZone(GeoZone.stop)
      ..markMissedWake()
      ..endRun()
      ..background();
    expect(
      mode.beginRun(mode: ThresholdMode.geo, detail: '', savedMap: true),
      isNull,
    );
    expect(mode.session, isNull);
    expect(mode.toMark, isNull);
    expect(await mode.screenshot(), (false, 'Тестовый режим выключен'));
    expect(platform.calls, 0);
    expect(base.listSync(), isEmpty);
  });

  test(
    'the switch is remembered and opens the folder at the next launch',
    () async {
      await mode.setEnabled(true);
      expect((mode.enabled, platform.enabled), (true, true));
      final next = TestMode(platform: platform);
      await next.load();
      expect(next.enabled, isTrue);
      next.dispose();
      await mode.setEnabled(false);
      expect((mode.enabled, platform.enabled), (false, false));
    },
  );

  test('a session covers one Start..Stop and the events before it', () async {
    await mode.setEnabled(true);
    mode.markZone(GeoZone.entrance);
    final first = mode.session!;
    start();
    expect(mode.session, same(first));
    mode.endRun();
    mode.markZone(GeoZone.stop); // after Stop: still this session
    time.ms += 1000;
    start();
    final second = mode.session!;
    expect(second, isNot(same(first)));
    expect(second.name, isNot(first.name));
    expect(mode.lastMark, isNull);
    await first.close();
    expect(
      [for (final r in table(first.directory, 'gt_marks.csv')) r['true_zone']],
      ['entrance', 'stop'],
    );
    expect(first.name, matches(r'^session_\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d$'));
    expect(await mode.sessionNames(), [second.name, first.name]);
  });

  test('frames: one row per detection, one empty row for none', () async {
    await mode.setEnabled(true);
    start();
    time.ms = 500700;
    mode.frameStarts(1, at(GeoZone.crossing));
    time.ms = 500703; // the evaluation took 3 ms
    mode.frame(
      detections: [
        {
          'class_name': 'Teraffic Barrel',
          'confidence': 0.123456789,
          'bbox': [1.0, 2.004, 30.5, 40.0],
        },
        {
          'class_name': 'Person',
          'confidence': 0.5,
          'bbox': [5.0, 6.0, 7.0, 8.0],
        },
      ],
      imageWidth: 720,
      imageHeight: 1280,
      frameAgeMs: 187.26,
    );
    mode
      ..frameStarts(
        2,
        const ZoneEstimate(zone: GeoZone.other, reason: ZoneReason.noGps),
      )
      ..frame(
        detections: const [],
        imageWidth: 720,
        imageHeight: 1280,
        frameAgeMs: 100,
      );
    await mode.session!.close();
    final rows = table(mode.session!.directory, 'frames.csv');
    expect(rows, hasLength(3));
    expect(rows[0], {
      't_ms': '500700',
      'lat': '10.0',
      'lon': '20.0',
      'gps_acc_m': '5.0',
      'gps_age_ms': '400',
      'zone': 'crossing',
      'class': 'traffic barrel',
      'conf': '0.123457',
      'x1': '1.0',
      'y1': '2.0',
      'x2': '30.5',
      'y2': '40.0',
      'wall_ms': '${FakeTime.start.millisecondsSinceEpoch + 700}',
      'seq': '1',
      'img_w': '720',
      'img_h': '1280',
      'frame_age_ms': '187.3',
      'zone_reason': 'map',
      'jpeg': '',
    });
    expect((rows[1]['class'], rows[1]['t_ms']), ('person', '500700'));
    expect(
      (rows[2]['class'], rows[2]['conf'], rows[2]['lat'], rows[2]['zone']),
      ('', '', '', 'other'),
    );
    final info = jsonDecode(
      File('${mode.session!.directory.path}/session.json').readAsStringSync(),
    ) as Map;
    expect(info['counts'], containsPair('frames', 2));
    expect((info['run'] as Map)['mode'], 'uniform');
  });

  test('every fifth result asks for a whole frame, once', () async {
    await mode.setEnabled(true);
    expect(mode.wantsPicture(5), isFalse, reason: 'nothing is recorded yet');
    start();
    // ignore: deprecated_member_use
    CameraImage image({required bool whole}) => CameraImage.fromPlatformData({
      'format': whole ? 17 : sampledFrameFormat,
      'width': 4,
      'height': 4,
      'planes': [
        {'bytes': Uint8List(24), 'bytesPerRow': 4},
      ],
    });
    final asked = <int>[];
    for (var seq = 1; seq <= 20; seq++) {
      // The frame of this result was taken while the one before it was
      // analysed, so only results up to seq - 2 were known.
      final whole = seq != 10 && mode.wantsPicture(seq);
      if (mode.wantsPicture(seq)) asked.add(seq);
      mode
        ..frameStarts(seq, ZoneEstimate.off)
        ..frame(
          detections: const [],
          imageWidth: 720,
          imageHeight: 1280,
          frameAgeMs: 100,
          image: image(whole: whole),
        );
      await pumpEventQueue();
    }
    // Result 10 got only the detector's pixels; the next whole frame is
    // asked for two results later.
    expect(asked, [5, 10, 12, 17]);
    await mode.session!.close();
    expect(
      table(
        mode.session!.directory,
        'frames.csv',
      ).where((row) => row['jpeg']!.isNotEmpty).map((row) => row['seq']),
      ['5', '12', '17'],
    );
  });

  test('a command by voice: every time in one scale, then the marks', () async {
    await mode.setEnabled(true);
    final notice = 'Запрашиваю подробное описание на сервере';
    final owner = Object();
    time.ms = 600050; // the event reaches Dart later than the detector fired
    mode
      ..wakeListening(true)
      ..voiceBegin(fromWake: true, wakeMs: 600000, score: .93);
    time.ms = 602400;
    mode
      ..voiceRecognized('опиши окружение', cmdEndMs: 601300, finalMs: 602350)
      ..voiceMatched('describeEnvironment')
      ..voiceAck(notice);
    time.ms = 602600;
    mode.speech(SpeechTrace(started: true, text: notice));
    time.ms = 605000;
    mode.speech(SpeechTrace(started: false, text: notice, reason: 'completed'));
    time.ms = 605100;
    mode.vlm('request');
    // A warning in between is not the answer.
    mode.speech(const SpeechTrace(started: true, text: 'Нагрев'));
    time.ms = 607000;
    mode.vlm('sentence');
    time.ms = 607200;
    mode.speech(
      SpeechTrace(started: true, text: 'На снимке двор.', owner: owner),
    );
    time.ms = 609000;
    mode
      ..speech(
        SpeechTrace(
          started: false,
          text: 'На снимке двор.',
          owner: owner,
          reason: 'completed',
        ),
      )
      ..speech(SpeechTrace(started: true, text: 'Справа вход.', owner: owner));
    time.ms = 611000;
    mode
      ..speech(
        SpeechTrace(
          started: false,
          text: 'Справа вход.',
          owner: owner,
          reason: 'completed',
        ),
      )
      ..voiceAnswer('На снимке двор. Справа вход.', {'model': 'qwen'})
      ..voiceFinish();
    expect(mode.toMark!.id, 1);
    mode.markVoice(mode.toMark!, correct: true);
    expect(mode.toMark, isNull);

    // The wake word fired on its own: nothing was said.
    time.ms = 620000;
    mode
      ..voiceBegin(fromWake: true, wakeMs: 620000, score: .9)
      ..voiceError('no_command')
      ..voiceFinish();
    mode.markFalseWake(mode.toMark!);

    // Heard wrongly, with what was said.
    time.ms = 630000;
    mode
      ..voiceBegin(fromWake: false)
      ..voiceRecognized('стоп', cmdEndMs: 631000, finalMs: 632000)
      ..voiceMatched('stop')
      ..voiceError('not_executed')
      ..voiceFinish();
    mode.markVoice(mode.toMark!, correct: false, said: 'столб, да');

    // Said, but nothing happened; the second time the app had been speaking.
    time.ms = 640000;
    mode.markMissedWake();
    mode
      ..wakeListening(false)
      ..wakeListening(true);
    time.ms += TestMode.missWindowMs - 1;
    mode.markMissedWake();

    await mode.session!.close();
    final rows = table(mode.session!.directory, 'voice_commands.csv');
    _matchesFixture(
      'voice_commands.csv',
      File('${mode.session!.directory.path}/voice_commands.csv')
          .readAsStringSync(),
    );
    expect(rows.map((r) => r['trigger']), [
      'wake',
      'wake',
      'button',
      'missed',
      'missed',
    ]);
    expect(rows[0], {
      'id': '1',
      't_wake_ms': '600000',
      't_cmd_end_ms': '601300',
      'recognized_text': 'опиши окружение',
      'matched_command': 'describeEnvironment',
      'source': 'qwen',
      't_request_sent_ms': '605100',
      't_first_sentence_ms': '607000',
      't_speech_start_ms': '607200',
      't_speech_end_ms': '611000',
      'error': '',
      'said_text': 'опиши окружение',
      'correct': '1',
      'trigger': 'wake',
      'false_wake': '0',
      't_final_ms': '602350',
      't_ack_start_ms': '602600',
      't_row_ms': '600050',
      'wall_ms': '${FakeTime.start.millisecondsSinceEpoch + 100050}',
      'wake_score': '0.930',
    });
    expect((rows[1]['false_wake'], rows[1]['error']), ('1', 'no_command'));
    expect(
      (rows[2]['t_wake_ms'], rows[2]['correct'], rows[2]['said_text']),
      ('', '0', 'столб, да'),
    );
    expect(rows[3]['error'], 'wake_missed');
    expect(rows[4]['error'], 'wake_missed_mic_busy');
  });

  test('who answered, and why there is no answer', () async {
    await mode.setEnabled(true);
    for (final (answer, measured) in <(String?, Map<String, dynamic>)>[
      ('a', {'provider': 'claude'}),
      ('a', {'provider': 'offline_ocr'}),
      ('a', {'stream_error': 'reset'}),
      (null, {}),
    ]) {
      mode
        ..voiceBegin(fromWake: true)
        ..voiceAnswer(answer, measured)
        ..voiceFinish();
    }
    mode
      ..voiceBegin(fromWake: true)
      ..vlm('error', error: StateError('VLM HTTP 504'))
      ..voiceAnswer(null, null)
      ..voiceFinish();
    expect(
      [for (final r in mode.session!.voice.rows) (r.source, r.error)],
      [
        ('claude', ''),
        ('ocr', ''),
        ('qwen', 'answer_cut: reset'),
        ('none', 'vlm_cancelled'),
        ('none', 'Bad state: VLM HTTP 504'),
      ],
    );
  });

  test(
    'a wake word during speech is its own row, the running one goes on',
    () async {
      await mode.setEnabled(true);
      mode
        ..voiceBegin(fromWake: false)
        ..wakeWithoutCommand('app_speaking', wakeMs: 499000, score: .9)
        ..voiceMatched('help')
        ..voiceFinish();
      final rows = mode.session!.voice.rows;
      expect(
        [for (final r in rows) r.trigger],
        [VoiceTrigger.button, VoiceTrigger.wake],
      );
      expect((rows[0].matchedCommand, rows[0].error), ('help', ''));
      expect((rows[1].wakeMs, rows[1].error), (499000, 'app_speaking'));
    },
  );

  test('a folder that cannot be written never reaches the app', () async {
    await mode.setEnabled(true);
    final file = File('${base.path}/not_a_folder')..writeAsStringSync('x');
    final broken = TestMode(
      platform: FakePlatform(Directory(file.path)),
      clock: BootClock.fake(() => time.ms),
      wall: time.wall,
    );
    await broken.setEnabled(true);
    expect(
      broken.beginRun(mode: ThresholdMode.uniform, detail: '', savedMap: true),
      isNull,
    );
    broken
      ..frameStarts(1, ZoneEstimate.off)
      ..frame(
        detections: const [],
        imageWidth: 1,
        imageHeight: 1,
        frameAgeMs: 0,
      )
      ..markZone(GeoZone.stop)
      ..voiceBegin(fromWake: true)
      ..voiceFinish();
    expect((await broken.screenshot()).$1, isFalse);
    broken.dispose();
  });

  test('screenshot and export use the session folder', () async {
    await mode.setEnabled(true);
    final (saved, name) = await mode.screenshot();
    expect((saved, name), (true, '500000.png'));
    final session = mode.session!;
    expect(
      File('${session.directory.path}/screenshots/$name').existsSync(),
      isTrue,
    );
    expect(await mode.export(session.name), isNull);
    expect(platform.shared, ['${base.path}/${session.name}']);
    platform.failScreenshot = true;
    expect((await mode.screenshot()).$1, isFalse);
  });

  group('saved map', () {
    final zones = SavedMapZones(_DiskBundle());

    test(
      'gives the objects around a point in the answer shape of the site',
      () async {
        final map = jsonDecode(
          File(SavedMapZones.assetPath).readAsStringSync(),
        ) as Map<String, dynamic>;
        final crossing = (map['features'] as List).firstWhere((f) {
          final c = (f as Map)['geometry'] as Map;
          return f['zone'] == 'crossing' &&
              c['type'] == 'Point' &&
              (c['coordinates'] as List)[1] > 43.235 &&
              (c['coordinates'] as List)[1] < 43.245;
        }) as Map;
        final [
          lon,
          lat,
        ] = ((crossing['geometry'] as Map)['coordinates'] as List)
            .cast<double>();
        final config = SafetyConfig.current.geo;
        final answer = await zones.fetch(LatLng(lat, lon), 60);
        final features = [
          for (final f in answer['features'] as List) ZoneFeature.fromJson(f)!,
        ];
        expect(
          classifyZone(LatLng(lat, lon), features, config).zone,
          GeoZone.crossing,
        );
        expect(
          features.every((f) => f.distanceTo(LatLng(lat, lon)) <= 60),
          isTrue,
        );
        expect(
          (answer['features'] as List).length,
          lessThan((map['features'] as List).length),
        );
      },
    );

    test('GPS alone gives the zone: no key, no network', () async {
      final map = jsonDecode(
        File(SavedMapZones.assetPath).readAsStringSync(),
      ) as Map<String, dynamic>;
      final [lon, lat] =
          ((map['features'] as List).firstWhere((f) {
                    final g = (f as Map)['geometry'] as Map,
                        c = g['coordinates'] as List;
                    return f['zone'] == 'crossing' &&
                        g['type'] == 'Point' &&
                        (c[1] as num) > 43.235 &&
                        (c[1] as num) < 43.245;
                  })['geometry']['coordinates']
                  as List)
              .cast<double>();
      final location = _Walk(LatLng(lat, lon));
      final service = GeoZoneService(location: location, fetcher: zones);
      addTearDown(service.stop);
      await service.start();
      await pumpEventQueue();
      final here = service.estimate();
      expect((here.zone, here.reason), (GeoZone.crossing, ZoneReason.map));
      expect(service.lastError, isNull);

      location.moves.add(const LocationFix(LatLng(43.30, 76.92), accuracy: 5));
      await pumpEventQueue();
      expect(service.estimate().zone, GeoZone.other);
      expect(service.lastError, contains(SavedMapZones.outside));
    });

    test('outside its rectangle is an error, not "nothing around"', () async {
      for (final point in const [
        LatLng(43.2601, 76.92),
        LatLng(43.2499, 76.92), // inside, but the circle is not
      ]) {
        await expectLater(
          zones.fetch(point, 60),
          throwsA(
            isA<StateError>().having(
              (e) => e.message,
              'message',
              SavedMapZones.outside,
            ),
          ),
        );
      }
    });
  });

  test(
    'the recorded walk is what the safety loop did, and changes nothing',
    () async {
      final saved = SafetyConfig.current;
      SafetyConfig.current = SafetyConfig.fromJson(
        jsonDecode(File(SafetyConfig.assetPath).readAsStringSync())
            as Map<String, dynamic>,
      );
      addTearDown(() => SafetyConfig.current = saved);
      final source = jsonDecode(
        File('test/fixtures/safety_loop_replay.json').readAsStringSync(),
      ) as Map<String, dynamic>;
      final [width, height] = (source['image'] as List).cast<int>();
      final frames = (source['frames'] as List)
          .take(130)
          .cast<Map<String, dynamic>>();

      await mode.setEnabled(true);
      start(ThresholdMode.geo);
      DateTime now() =>
          DateTime.fromMillisecondsSinceEpoch(time.ms, isUtc: true);
      final watched = SafetyService(clock: now)
        ..detail = WarningDetail.brief
        ..onTrack = mode.track;
      final plain = SafetyService(clock: now)..detail = WarningDetail.brief;
      List<Object> alertsOf(
        SafetyService service,
        Map<String, dynamic> frame,
        GeoZone zone,
      ) => [
        for (final a in service.evaluate(
          detections: frame['detections'] as List,
          imageWidth: width,
          imageHeight: height,
          frameAgeMs: (frame['frame_age_ms'] as num).toDouble(),
          geo: GeoContext(zone: zone, mode: ThresholdMode.geo),
          frameSeq: frame['seq'] as int,
        ))
          a,
      ];
      var speakAgain = 0;
      (int, SafetyAlert)? speaking;
      for (final frame in frames) {
        time.ms = 500000 + (frame['t_us'] as int) ~/ 1000 - 1000;
        if (speaking != null && time.ms >= speaking.$1) {
          mode.speech(
            SpeechTrace(
              started: false,
              text: speaking.$2.text,
              alert: speaking.$2,
              reason: 'completed',
            ),
          );
          speaking = null;
        }
        final zone = GeoZone.parse(frame['zone']);
        if ((frame['seq'] as int) % 40 == 5) mode.markZone(zone);
        mode.frameStarts(frame['seq'] as int, at(zone));
        final alerts = alertsOf(watched, frame, zone).cast<SafetyAlert>();
        expect(
          [for (final a in alerts) _json(a)],
          [
            for (final a in alertsOf(plain, frame, zone).cast<SafetyAlert>())
              _json(a),
          ],
        );
        mode.frame(
          detections: frame['detections'] as List,
          imageWidth: width,
          imageHeight: height,
          frameAgeMs: (frame['frame_age_ms'] as num).toDouble(),
        );
        if (alerts.isNotEmpty && time.ms >= speakAgain && speaking == null) {
          mode.speech(
            SpeechTrace(
              started: true,
              text: alerts.first.text,
              alert: alerts.first,
            ),
          );
          speaking = (time.ms + 1300, alerts.first);
          speakAgain = time.ms + 5000;
        }
      }
      mode.endRun();
      final session = mode.session!;
      await session.close();
      expect(session.loggingErrors, 0);
      final events = table(session.directory, 'events.csv');
      expect(
        {for (final e in events) e['event']},
        {'above_threshold_first', 'confirm', 'speech_start', 'speech_end'},
      );
      // Lowered thresholds near danger are in the file as they were applied.
      expect(
        events.any(
          (e) =>
              e['class'] == 'bus' &&
              e['zone'] == 'roadway' &&
              e['threshold_used'] == '0.15',
        ),
        isTrue,
      );
      final times = {
        for (final f in table(session.directory, 'frames.csv')) f['t_ms'],
      };
      expect(
        events
            .where((e) => !e['event']!.startsWith('speech'))
            .every((e) => times.contains(e['t_ms'])),
        isTrue,
      );

      final info = jsonDecode(
        File('${session.directory.path}/session.json').readAsStringSync(),
      ) as Map<String, dynamic>;
      // The time zone of the machine is not part of the fixture.
      info['name'] = 'session_fixture';
      (info['started'] as Map)
        ..remove('local')
        ..remove('utc_offset_min');
      final written = {
        'session.json': '${const JsonEncoder.withIndent('  ').convert(info)}\n',
        for (final name in ['frames.csv', 'events.csv', 'gt_marks.csv'])
          name: File('${session.directory.path}/$name').readAsStringSync(),
      };
      written.forEach(_matchesFixture);
    },
  );

  test('TestSession keeps two sessions of one second apart', () {
    final a = TestSession.create(base, nowMs: 1, wall: FakeTime.start);
    final b = TestSession.create(base, nowMs: 2, wall: FakeTime.start);
    expect(b.name, '${a.name}_2');
    return Future.wait([a.close(), b.close()]);
  });
}

/// The file of test/fixtures/test_session/ is exactly what the app wrote.
void _matchesFixture(String name, String text) {
  final file = File('test/fixtures/test_session/$name');
  if (Platform.environment['UPDATE_FIXTURES'] == '1' || !file.existsSync()) {
    file.createSync(recursive: true);
    file.writeAsStringSync(text);
  }
  expect(
    file.readAsStringSync().replaceAll('\r\n', '\n'),
    text,
    reason: '$name changed; regenerate with UPDATE_FIXTURES=1',
  );
}

Map<String, Object?> _json(SafetyAlert a) => {
  'key': a.key,
  'text': a.text,
  'priority': a.priority,
  'evidence': [for (final e in a.evidence) e.toJson()],
};

class _Walk implements LocationSource {
  _Walk(this.start);
  final LatLng start;
  final moves = StreamController<LocationFix>();
  @override
  Future<LocationFix> current() async => LocationFix(start, accuracy: 5);
  @override
  Stream<LocationFix> fixes() => moves.stream;
}

class _DiskBundle extends CachingAssetBundle {
  @override
  Future<ByteData> load(String key) async =>
      ByteData.sublistView(await File(key).readAsBytes());
}
