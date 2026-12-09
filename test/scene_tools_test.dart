import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:navisense/core/detection.dart';
import 'package:navisense/services/cloud_access.dart';
import 'package:navisense/services/cloud_vlm_backend.dart';
import 'package:image/image.dart' as img;
import 'package:navisense/services/distance_estimator.dart';
import 'package:navisense/services/jpeg_crop.dart';
import 'package:navisense/services/offline_ocr_backend.dart';
import 'package:navisense/services/navigation/compass.dart';
import 'package:navisense/services/voice_command_handler.dart';
import 'package:navisense/services/voice_command_parser.dart';
import 'package:navisense/services/voice_command_router.dart';
import 'package:navisense/services/vlm_service.dart';

Detection det(String name, List<double> box, {double confidence = 0.9}) =>
    Detection(className: name, confidence: confidence, box: box);

const level = CameraTilt(pitch: 0, roll: 0);

void main() {
  group('DistanceEstimator', () {
    const estimator = DistanceEstimator(cameraHeight: 1.3);

    test('ground geometry', () {
      // 1.3 m / tan(20 deg) when the camera looks 20 degrees down.
      expect(
        estimator.groundDistance(y: 0.5, pitch: -20, verticalFov: 66),
        closeTo(3.57, 0.01),
      );
      // A quarter frame below the centre of a level 66-degree camera: ~4 m.
      expect(
        estimator.groundDistance(y: 0.75, pitch: 0, verticalFov: 66),
        closeTo(4.0, 0.05),
      );
      // Above the horizon the ray never meets the ground.
      expect(
        estimator.groundDistance(y: 0.4, pitch: 0, verticalFov: 66),
        isNull,
      );
    });

    test('speaks the nearest central obstacle', () {
      final text = estimator.describe(
        detections: [
          det('Person', [40, 100, 80, 900]), // left, nearer
          det('Electrical Pole', [500, 200, 580, 960]), // centre
          det('Building', [0, 0, 1080, 700]), // scene context, ignored
        ],
        imageWidth: 1080,
        imageHeight: 1280,
        tilt: level,
        verticalFov: 66,
      );
      expect(text, 'Столб впереди, примерно 4 метра.');
    });

    test('side, clipped bottom and far objects', () {
      String one(List<double> box) => estimator.describe(
        detections: [det('Person', box)],
        imageWidth: 1000,
        imageHeight: 1000,
        tilt: level,
        verticalFov: 66,
      );
      expect(one([700, 100, 900, 750]), 'Человек справа, примерно 4 метра.');
      expect(
        one([400, 300, 600, 1000]),
        'Человек впереди, ближе 2 метров. Осторожно.',
      );
      expect(one([400, 300, 600, 580]), 'Человек впереди, дальше 10 метров.');
      expect(one([400, 100, 600, 450]), contains('наклоните камеру'));
    });

    test('refuses without tilt, with roll or without objects', () {
      String run(CameraTilt? tilt, List<Detection> detections) =>
          estimator.describe(
            detections: detections,
            imageWidth: 1000,
            imageHeight: 1000,
            tilt: tilt,
            verticalFov: 66,
          );
      final person = [
        det('Person', [400, 100, 600, 750]),
      ];
      expect(run(null, person), contains('наклон телефона'));
      expect(
        run(const CameraTilt(pitch: 0, roll: 35), person),
        contains('без наклона вбок'),
      );
      expect(run(level, const []), contains('нет объектов'));
      expect(
        run(level, [
          // Below the person threshold (0.15, config) though above the
          // 0.10 decode floor.
          det('Person', [400, 100, 600, 750], confidence: 0.12),
        ]),
        contains('нет объектов'),
      );
      // A 0.4 person is enough on device, not from the untuned server model.
      final unsure = [
        det('Person', [400, 100, 600, 750], confidence: 0.4),
      ];
      expect(run(level, unsure), contains('Человек'));
      expect(
        estimator.describe(
          detections: unsure,
          imageWidth: 1000,
          imageHeight: 1000,
          tilt: level,
          verticalFov: 66,
          serverModel: true,
        ),
        contains('нет объектов'),
      );
    });

    test('meters wording', () {
      expect(DistanceEstimator.spokenMeters(0.4), 'полметра');
      expect(DistanceEstimator.spokenMeters(1.4), '1,5 метра');
      expect(DistanceEstimator.spokenMeters(1.1), '1 метр');
      expect(DistanceEstimator.spokenMeters(3.2), '3 метра');
      expect(DistanceEstimator.spokenMeters(6.6), '7 метров');
      expect(DistanceEstimator.spokenMeters(1.6, genitive: true), '1,5 метра');
      expect(DistanceEstimator.spokenMeters(5, genitive: true), '5 метров');
    });
  });

  group('NativeCompass sharing', () {
    test('runs while any owner holds it and reports tilt', () {
      var listens = 0;
      final compass = NativeCompass(
        listen: (_) {
          listens++;
          return null;
        },
      );
      final distance = Object();
      compass.start(); // navigation
      compass.hold(distance);
      expect(listens, 1);
      compass.onEvent({
        'heading': null,
        'accuracy': 3,
        'pitch': -15.0,
        'roll': 2.0,
      });
      expect(compass.tilt?.pitch, -15);
      expect(compass.heading, isNull);
      compass.release(distance);
      expect(compass.tilt, isNotNull, reason: 'navigation still holds it');
      compass.stop();
      expect(compass.tilt, isNull);
    });
  });

  group('CloudVlmBackend', () {
    final frame = VlmFrame(
      Uint8List.fromList([0xff, 0xd8, 1, 2, 0xff, 0xd9]),
      DateTime.utc(2026, 12, 2, 10),
    );
    const key = 'navi_abcdefghijklmnopqrstuvwxyz012345';

    Future<CloudAccess> cloud([String? saved = key]) async {
      final access = CloudAccess(
        baseUrl: 'https://navi.example/site',
        store: MemoryCloudTokenStore(saved),
      );
      await access.load();
      return access;
    }

    http.Response reply(Map<String, dynamic> body, [int status = 200]) =>
        http.Response.bytes(utf8.encode(jsonEncode(body)), status);

    test('sends the image to the website, never to Anthropic', () async {
      late http.Request sent;
      final backend = CloudVlmBackend(
        await cloud(),
        client: MockClient((request) async {
          sent = request;
          return reply({
            'status': 'success',
            'description': 'На снимке **тротуар**, слева дерево.',
            'model': 'claude-opus-5-5',
            'stop_reason': 'end_turn',
          });
        }),
      );
      final result = await backend.describe(frame, 'id-1', Future.value());
      expect(result['description'], 'На снимке тротуар, слева дерево.');
      expect(result['request_id'], 'id-1');
      expect(result['status'], 'success');
      expect(result['captured_at'], frame.capturedAt.toIso8601String());
      expect(
        sent.url.toString(),
        'https://navi.example/site/api/mobile/v1/describe/',
      );
      expect(sent.headers['Authorization'], 'Bearer $key');
      expect(sent.headers.keys, isNot(contains('x-api-key')));
      expect(sent.headers['content-type'], startsWith('multipart/form-data'));
      final body = latin1.decode(sent.bodyBytes);
      expect(body, contains('name="task"\r\n\r\ndescribe'));
      expect(body, contains('filename="frame.jpg"'));
      expect(body, contains('content-type: image/jpeg'));
    });

    test('errors carry a spoken explanation', () async {
      Future<Object?> fail(http.Response response) async {
        final backend = CloudVlmBackend(
          await cloud(),
          client: MockClient((_) async => response),
        );
        try {
          await backend.describe(frame, 'x', Future.value());
        } catch (error) {
          return error;
        }
        return null;
      }

      String spoken(Object? error) => (error as SpokenVlmError).spokenMessage;
      expect(
        spoken(await fail(reply({'error': 'invalid_token'}, 401))),
        contains('Ключ устройства'),
      );
      expect(
        spoken(await fail(reply({'error': 'refusal'}, 422))),
        contains('отказалась'),
      );
      expect(
        spoken(await fail(reply({'error': 'rate_limited'}, 429))),
        contains('через минуту'),
      );
      expect(
        spoken(await fail(reply({'error': 'not_configured'}, 503))),
        contains('не настроено'),
      );
      expect(await fail(http.Response('', 200)), isA<CloudVlmException>());
    });

    test('long answers keep whole sentences', () {
      final long = List.filled(40, 'На снимке длинная улица.').join(' ');
      final short = CloudVlmBackend.shorten(long);
      expect(short.length, lessThanOrEqualTo(CloudVlmBackend.maxDescription));
      expect(short.endsWith('.'), isTrue);
    });

    test('without a device key nothing is sent', () async {
      var calls = 0;
      final backend = CloudVlmBackend(
        await cloud(null),
        client: MockClient((_) async {
          calls++;
          return http.Response('', 200);
        }),
      );
      await expectLater(
        backend.describe(frame, 'x', Future.value()),
        throwsStateError,
      );
      expect(calls, 0);
    });
  });

  group('CloudAccess', () {
    test('only https website addresses are used', () {
      expect(parseCloudUrl(''), isNull);
      expect(parseCloudUrl('http://navi.example/'), isNull);
      expect(parseCloudUrl('https://user@navi.example/'), isNull);
      expect(
        parseCloudUrl('https://navi.example')!.resolve('api/mobile/v1/x'),
        Uri.parse('https://navi.example/api/mobile/v1/x'),
      );
    });

    test('device keys are checked, saved and removed', () async {
      final store = MemoryCloudTokenStore();
      final access = CloudAccess(
        baseUrl: 'https://navi.example/',
        store: store,
      );
      await access.load();
      expect(access.configured, isFalse);
      expect(() => access.setKey('sk-ant-123'), throwsFormatException);
      await access.setKey(' navi_abcdefghijklmnopqrstuvwxyz012345 ');
      expect(store.value, 'navi_abcdefghijklmnopqrstuvwxyz012345');
      expect(access.configured, isTrue);
      expect(access.keyHint, 'navi_abcd…');
      await access.setKey('');
      expect(store.value, isNull);
      expect(access.configured, isFalse);
      final noSite = CloudAccess(baseUrl: '', store: MemoryCloudTokenStore());
      expect(noSite.available, isFalse);
    });
  });

  group('FallbackVlmBackend', () {
    final frame = VlmFrame(Uint8List.fromList([1]), DateTime.utc(2026, 12, 2));
    // A request that nobody cancels.
    final open = Completer<void>().future;

    test('Claude first, Qwen on failure, Qwen alone without a key', () async {
      final claude = _FakeBackend('claude');
      final qwen = _FakeBackend('qwen');
      var keyed = true, lan = true;
      final backend = FallbackVlmBackend(
        primary: claude,
        secondary: qwen,
        primaryEnabled: () => keyed,
        secondaryAvailable: () => lan,
      );
      expect((await backend.describe(frame, 'a', open))['by'], 'claude');
      claude.fail = true;
      final fallback = await backend.describe(frame, 'b', open);
      expect(fallback['by'], 'qwen');
      expect(fallback['fallback_from'], 'claude');
      expect(backend.lastProvider, 'qwen');
      lan = false;
      await expectLater(
        backend.describe(frame, 'c', open),
        throwsA(isA<CloudVlmException>()),
      );
      keyed = false;
      lan = true;
      claude.fail = false;
      expect((await backend.describe(frame, 'd', open))['by'], 'qwen');
      expect(claude.calls, 3);
    });

    test('a slow cloud is aborted and gives way to the LAN model', () async {
      final claude = _FakeBackend('claude')..delay = const Duration(seconds: 5);
      final backend = FallbackVlmBackend(
        primary: claude,
        secondary: _FakeBackend('qwen'),
        primaryEnabled: () => true,
        secondaryAvailable: () => true,
        primaryTimeout: const Duration(milliseconds: 50),
      );
      expect((await backend.describe(frame, 'x', open))['by'], 'qwen');
      expect(claude.aborted, isTrue, reason: 'the cloud request is closed');
    });

    group('hedged', () {
      FallbackVlmBackend hedged(_FakeBackend claude, _FakeBackend qwen) =>
          FallbackVlmBackend(
            primary: claude,
            secondary: qwen,
            primaryEnabled: () => true,
            secondaryAvailable: () => true,
            hedgeAfter: const Duration(milliseconds: 20),
          );

      test('a fast primary never starts the secondary', () async {
        final qwen = _FakeBackend('qwen');
        final backend = hedged(_FakeBackend('claude'), qwen);
        expect((await backend.describe(frame, 'a', open))['by'], 'claude');
        await Future<void>.delayed(const Duration(milliseconds: 40));
        expect(qwen.calls, 0);
      });

      test(
        'a slow primary races the secondary; the first answer wins',
        () async {
          final claude = _FakeBackend('claude')
            ..delay = const Duration(seconds: 5);
          final qwen = _FakeBackend('qwen')
            ..delay = const Duration(milliseconds: 10);
          final backend = hedged(claude, qwen);
          final answer = await backend.describe(frame, 'b', open);
          expect(answer['by'], 'qwen');
          expect(answer['fallback_from'], 'claude');
          expect(backend.lastProvider, 'qwen');
          await Future<void>.delayed(Duration.zero);
          expect(claude.aborted, isTrue, reason: 'the loser is closed');
        },
      );

      test(
        'the primary still wins if it answers first after the hedge',
        () async {
          final claude = _FakeBackend('claude')
            ..delay = const Duration(milliseconds: 60);
          final qwen = _FakeBackend('qwen')..delay = const Duration(seconds: 5);
          final backend = hedged(claude, qwen);
          expect((await backend.describe(frame, 'c', open))['by'], 'claude');
          await Future<void>.delayed(Duration.zero);
          expect(qwen.calls, 1);
          expect(qwen.aborted, isTrue);
        },
      );

      test(
        'a failed primary falls back at once, not after the hedge',
        () async {
          final qwen = _FakeBackend('qwen');
          final backend = hedged(_FakeBackend('claude')..fail = true, qwen);
          final watch = Stopwatch()..start();
          expect((await backend.describe(frame, 'd', open))['by'], 'qwen');
          expect(watch.elapsedMilliseconds, lessThan(20));
        },
      );

      test('a streaming secondary that speaks first owns the answer', () async {
        final heard = <String>[];
        final claude = _FakeBackend('claude')
          ..delay = const Duration(seconds: 5);
        final qwen = _FakeBackend('qwen')
          ..sentences = ['Слева стул.']
          ..delay = const Duration(milliseconds: 30);
        final backend = hedged(claude, qwen);
        final answer = backend.describe(
          frame,
          's',
          open,
          onSentence: heard.add,
        );
        await Future<void>.delayed(const Duration(milliseconds: 25));
        expect(heard, ['Слева стул.']);
        expect(claude.aborted, isTrue, reason: 'stopped at the sentence');
        expect((await answer)['by'], 'qwen');
        expect(backend.lastProvider, 'qwen');
      });

      test(
        'a primary that spoke owns the answer, even when it fails',
        () async {
          final heard = <String>[];
          final claude = _FakeBackend('claude')
            ..sentences = ['Справа дверь.']
            ..delay = const Duration(milliseconds: 60)
            ..fail = true;
          final qwen = _FakeBackend('qwen');
          final answer = hedged(
            claude,
            qwen,
          ).describe(frame, 't', open, onSentence: heard.add);
          await expectLater(answer, throwsA(isA<CloudVlmException>()));
          expect(heard, ['Справа дверь.']);
          expect(qwen.calls, 0, reason: 'no second answer after speech began');
          final plain = FallbackVlmBackend(
            primary: _FakeBackend('claude')
              ..sentences = ['Справа дверь.']
              ..fail = true,
            secondary: qwen,
            primaryEnabled: () => true,
            secondaryAvailable: () => true,
          );
          await expectLater(
            plain.describe(frame, 'u', open, onSentence: (_) {}),
            throwsA(isA<CloudVlmException>()),
          );
          expect(qwen.calls, 0);
        },
      );

      test('both failing is an error; a user cancel stops both', () async {
        final backend = hedged(
          _FakeBackend('claude')..fail = true,
          _FakeBackend('qwen')..fail = true,
        );
        await expectLater(
          backend.describe(frame, 'e', open),
          throwsA(isA<CloudVlmException>()),
        );
        final claude = _FakeBackend('claude')
          ..delay = const Duration(seconds: 5);
        final qwen = _FakeBackend('qwen')..delay = const Duration(seconds: 5);
        final cancel = Completer<void>();
        final answer = hedged(claude, qwen).describe(frame, 'f', cancel.future);
        await Future<void>.delayed(const Duration(milliseconds: 40));
        cancel.complete();
        await expectLater(answer, throwsA(isA<http.RequestAbortedException>()));
        expect([claude.aborted, qwen.aborted], [true, true]);
      });
    });

    test('a cancel by the user is not answered by the fallback', () async {
      final cancel = Completer<void>();
      final qwen = _FakeBackend('qwen');
      final backend = FallbackVlmBackend(
        primary: _FakeBackend('claude')..delay = const Duration(seconds: 5),
        secondary: qwen,
        primaryEnabled: () => true,
        secondaryAvailable: () => true,
      );
      final answer = backend.describe(frame, 'x', cancel.future);
      cancel.complete();
      await expectLater(answer, throwsA(isA<http.RequestAbortedException>()));
      expect(qwen.calls, 0);
    });
  });

  group('reading tasks', () {
    test(
      'the website gets the task and the read answer has no prefix',
      () async {
        late String sent;
        final access = CloudAccess(
          baseUrl: 'https://navi.example/',
          store: MemoryCloudTokenStore('navi_abcdefghijklmnopqrstuvwxyz012345'),
        );
        await access.load();
        final backend = CloudVlmBackend(
          access,
          client: MockClient((request) async {
            sent = latin1.decode(request.bodyBytes);
            return http.Response.bytes(
              utf8.encode(
                jsonEncode({
                  'status': 'success',
                  'description': 'Над дверью вывеска «Аптека 24».',
                }),
              ),
              200,
            );
          }),
        );
        var now = DateTime.utc(2026, 12, 2, 10);
        final service = VlmService(
          backend: backend,
          capture: () async =>
              VlmFrame(Uint8List.fromList([1, 2]), now, task: VlmTask.read),
          speak: (text, owner, isCurrent) async {},
          cancelSpeech: (_) {},
          clock: () => now,
        );
        expect(
          await service.describe(task: VlmTask.read),
          'Над дверью вывеска «Аптека 24».',
        );
        expect(sent, contains('name="task"\r\n\r\nread'));
        expect(VlmTask.read.question, contains('Прочитай'));
      },
    );

    test('a frame captured for another task is rejected', () async {
      final now = DateTime.utc(2026, 12, 2, 10);
      final service = VlmService(
        backend: _FakeBackend('claude'),
        capture: () async => VlmFrame(Uint8List.fromList([1]), now),
        speak: (text, owner, isCurrent) async {},
        cancelSpeech: (_) {},
        clock: () => now,
      );
      expect(await service.describe(task: VlmTask.bus), isNull);
      expect(service.state, VlmState.error);
    });

    test('bus box selection and crop', () {
      final box = largestBox(
        [
          det('Bus', [100, 100, 300, 300]),
          det('Bus', [400, 200, 900, 700]),
          det('Car', [0, 0, 1000, 1000]),
          det('Bus', [0, 0, 1000, 1000], confidence: 0.1),
        ],
        'bus',
        1000,
        1000,
      )!;
      expect(box.left, 0.4);
      expect(box.bottom, 0.7);
      final jpeg = Uint8List.fromList(
        img.encodeJpg(img.Image(width: 1000, height: 800)),
      );
      final cropped = img.decodeJpg(cropJpeg(jpeg, box))!;
      // 0.5 x 0.5 of the frame plus 15 % margin on each side.
      expect(cropped.width, closeTo(650, 2));
      expect(cropped.height, closeTo(520, 2));
      // Almost the whole frame: sent as is.
      expect(cropJpeg(jpeg, const NormalizedBox(0, 0, 1, 0.95)), same(jpeg));
    });
  });

  group('offline OCR', () {
    Map<String, dynamic> line(String text, double top, double bottom) => {
      'text': text,
      'score': 0.9,
      'left': 0.1,
      'top': top,
      'right': 0.9,
      'bottom': bottom,
    };
    VlmFrame frame(VlmTask task) => VlmFrame(
      Uint8List.fromList([1]),
      DateTime.utc(2026, 12, 2),
      task: task,
    );

    test('reads lines verbatim, Kazakh included', () async {
      final ocr = OfflineOcrBackend(
        read: (_) async => {
          'lines': [
            line('АПТЕКА 24', 0.1, 0.2),
            line('Дәріхана. Қош келдіңіз', 0.3, 0.35),
          ],
          'ms': 310,
        },
      );
      final result = await ocr.describe(
        frame(VlmTask.read),
        'r',
        Future.value(),
      );
      expect(
        result['description'],
        'Без интернета прочитано: «АПТЕКА 24». «Дәріхана. Қош келдіңіз».',
      );
      expect(result['provider'], 'offline_ocr');
      expect(OfflineOcrBackend.spokenText(const []), 'Текста не видно.');
      await expectLater(
        ocr.describe(frame(VlmTask.describe), 'd', Future.value()),
        throwsUnsupportedError,
      );
    });

    test('bus number is the tallest short token with digits', () {
      final lines = [
        const OcrLine('Маршрут 32 Вокзал', 0.9, 0.1, 0.05),
        const OcrLine('12А', 0.9, 0.3, 0.2),
        const OcrLine('2026', 0.9, 0.6, 0.3),
      ];
      expect(
        OfflineOcrBackend.spokenBus(lines),
        'Похоже, автобус номер 12А. Прочитано без интернета, проверьте.',
      );
      expect(
        OfflineOcrBackend.spokenBus([const OcrLine('ВОКЗАЛ', 1, 0, 0.3)]),
        'Номер автобуса не виден.',
      );
    });

    test('chain: Claude, then Qwen, then OCR only for reading', () async {
      final open = Completer<void>().future; // Nobody cancels.
      final claude = _FakeBackend('claude')..fail = true;
      final qwen = _FakeBackend('qwen')..fail = true;
      final ocr = _FakeBackend('ocr');
      var lan = false;
      final chain = FallbackVlmBackend(
        primary: FallbackVlmBackend(
          primary: claude,
          secondary: qwen,
          primaryEnabled: () => true,
          secondaryAvailable: () => lan,
        ),
        secondary: ocr,
        primaryEnabled: () => true,
        secondaryAvailable: () => true,
        secondaryAccepts: (f) => OfflineOcrBackend.supports(f.task),
      );
      expect(
        (await chain.describe(frame(VlmTask.read), 'a', open))['by'],
        'ocr',
      );
      lan = true;
      qwen.fail = false;
      expect(
        (await chain.describe(frame(VlmTask.read), 'b', open))['by'],
        'qwen',
      );
      claude.fail = false;
      expect(
        (await chain.describe(frame(VlmTask.bus), 'c', open))['by'],
        'claude',
      );
      claude.fail = true;
      lan = false;
      await expectLater(
        chain.describe(frame(VlmTask.describe), 'd', open),
        throwsA(isA<CloudVlmException>()),
      );
      expect(ocr.calls, 1);
    });
  });

  group('distance voice command', () {
    test('parser, router and handler', () async {
      for (final phrase in distancePhrases) {
        expect(VoiceCommandParser.parse(phrase), VoiceCommand.measureDistance);
      }
      final router = VoiceCommandRouter();
      router.begin(1);
      expect(
        router.route('Как далеко', session: 1, isFinal: true),
        VoiceCommand.measureDistance,
      );
      final handler = VoiceCommandHandler(
        start: () async => true,
        stop: () async {},
        scene: LocalSceneDescription(() => ''),
        previousMessage: () => '',
        setWarnings: (_) {},
        measureDistance: () async => 'Столб впереди, примерно 3 метра.',
      );
      expect(
        await handler.handle('сколько до препятствия'),
        'Столб впереди, примерно 3 метра.',
      );
    });

    test('every router phrase is in the Vosk grammar', () {
      final kotlin = File(
        'android/app/src/main/kotlin/kz/navisense/app/VoskBridge.kt',
      ).readAsStringSync();
      for (final phrase in VoiceCommandRouter.phrases.keys) {
        expect(kotlin, contains('"$phrase"'), reason: phrase);
      }
    });
  });
}

class _FakeBackend implements VlmBackend {
  _FakeBackend(this.name);
  final String name;
  bool fail = false;
  bool aborted = false;
  int calls = 0;
  Duration delay = Duration.zero;

  /// Streamed at once, before [delay] and before failing.
  List<String> sentences = const [];

  @override
  Future<Map<String, dynamic>> describe(
    VlmFrame frame,
    String requestId,
    Future<void> abort, {
    VlmSentenceSink? onSentence,
  }) async {
    calls++;
    sentences.forEach(onSentence ?? (_) {});
    if (delay > Duration.zero) {
      final stopped = await Future.any([
        Future<bool>.delayed(delay, () => false),
        abort.then((_) => true),
      ]);
      if (stopped) {
        aborted = true;
        throw http.RequestAbortedException(Uri.parse('https://navi.example'));
      }
    }
    if (fail) throw const CloudVlmException(0, 'network');
    return {'by': name, 'request_id': requestId};
  }

  @override
  Future<void> cancel(String requestId) async {}

  @override
  void dispose() {}
}
