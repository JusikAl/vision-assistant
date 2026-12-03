import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:yolo_live_detection/services/cloud_vlm_backend.dart';
import 'package:image/image.dart' as img;
import 'package:yolo_live_detection/services/distance_estimator.dart';
import 'package:yolo_live_detection/services/jpeg_crop.dart';
import 'package:yolo_live_detection/services/offline_ocr_backend.dart';
import 'package:yolo_live_detection/services/navigation/compass.dart';
import 'package:yolo_live_detection/services/voice_command_handler.dart';
import 'package:yolo_live_detection/services/voice_command_parser.dart';
import 'package:yolo_live_detection/services/voice_command_router.dart';
import 'package:yolo_live_detection/services/vlm_service.dart';

Map<String, dynamic> det(
  String name,
  List<double> box, {
  double confidence = 0.9,
}) => {'class_name': name, 'confidence': confidence, 'bbox': box};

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
      String run(CameraTilt? tilt, List<dynamic> detections) =>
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
          det('Person', [400, 100, 600, 750], confidence: 0.3),
        ]),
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

  group('ClaudeVlmBackend', () {
    final frame = VlmFrame(
      Uint8List.fromList([0xff, 0xd8, 1, 2, 0xff, 0xd9]),
      DateTime.utc(2026, 12, 2, 10),
    );

    http.Response reply(Map<String, dynamic> body, [int status = 200]) =>
        http.Response.bytes(utf8.encode(jsonEncode(body)), status);

    test('sends the image and returns the description', () async {
      late Map<String, dynamic> sent;
      late Map<String, String> headers;
      final backend = ClaudeVlmBackend(
        const CloudVlmConfig(apiKey: 'test-key'),
        client: MockClient((request) async {
          sent = jsonDecode(request.body) as Map<String, dynamic>;
          headers = request.headers;
          return reply({
            'model': 'claude-opus-5-5',
            'stop_reason': 'end_turn',
            'content': [
              {'type': 'thinking', 'thinking': ''},
              {'type': 'text', 'text': 'На снимке **тротуар**, слева дерево.'},
            ],
          });
        }),
      );
      final result = await backend.describe(frame, 'id-1', Future.value());
      expect(result['description'], 'На снимке тротуар, слева дерево.');
      expect(result['request_id'], 'id-1');
      expect(result['status'], 'success');
      expect(result['captured_at'], frame.capturedAt.toIso8601String());
      expect(headers['x-api-key'], 'test-key');
      expect(headers['anthropic-version'], '2026-10-21');
      expect(sent['model'], 'claude-opus-5-5');
      expect(sent['fallbacks'], 'default');
      expect(sent.containsKey('thinking'), isFalse);
      final image = (sent['messages'][0]['content'] as List).first as Map;
      expect(image['source']['media_type'], 'image/jpeg');
      expect(base64Decode(image['source']['data'] as String), frame.jpeg);
    });

    test('errors carry a spoken explanation', () async {
      Future<Object?> fail(http.Response response) async {
        final backend = ClaudeVlmBackend(
          const CloudVlmConfig(apiKey: 'k'),
          client: MockClient((_) async => response),
        );
        try {
          await backend.describe(frame, 'x', Future.value());
        } catch (error) {
          return error;
        }
        return null;
      }

      final denied = await fail(
        reply({
          'error': {'type': 'authentication_error'},
        }, 401),
      );
      expect((denied as SpokenVlmError).spokenMessage, contains('Ключ'));
      final refused = await fail(
        reply({'stop_reason': 'refusal', 'content': []}),
      );
      expect((refused as SpokenVlmError).spokenMessage, contains('отказалась'));
      final offline = await fail(http.Response('', 200));
      expect(offline, isNotNull);
    });

    test('long answers keep whole sentences', () {
      final long = List.filled(40, 'На снимке длинная улица.').join(' ');
      final short = ClaudeVlmBackend.shorten(long);
      expect(short.length, lessThanOrEqualTo(ClaudeVlmBackend.maxDescription));
      expect(short.endsWith('.'), isTrue);
    });

    test('without a key nothing is sent', () async {
      var calls = 0;
      final backend = ClaudeVlmBackend(
        const CloudVlmConfig(apiKey: ''),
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

  group('FallbackVlmBackend', () {
    final frame = VlmFrame(Uint8List.fromList([1]), DateTime.utc(2026, 12, 2));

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
      expect(
        (await backend.describe(frame, 'a', Future.value()))['by'],
        'claude',
      );
      claude.fail = true;
      final fallback = await backend.describe(frame, 'b', Future.value());
      expect(fallback['by'], 'qwen');
      expect(fallback['fallback_from'], 'claude');
      expect(backend.lastProvider, 'qwen');
      lan = false;
      await expectLater(
        backend.describe(frame, 'c', Future.value()),
        throwsA(isA<CloudVlmException>()),
      );
      keyed = false;
      lan = true;
      claude.fail = false;
      expect(
        (await backend.describe(frame, 'd', Future.value()))['by'],
        'qwen',
      );
      expect(claude.calls, 3);
    });

    test('a slow cloud gives way to the LAN model', () async {
      final backend = FallbackVlmBackend(
        primary: _FakeBackend('claude')..delay = const Duration(seconds: 5),
        secondary: _FakeBackend('qwen'),
        primaryEnabled: () => true,
        secondaryAvailable: () => true,
        primaryTimeout: const Duration(milliseconds: 50),
      );
      expect(
        (await backend.describe(frame, 'x', Future.value()))['by'],
        'qwen',
      );
    });
  });

  group('reading tasks', () {
    test(
      'Claude gets the task prompt and the read answer has no prefix',
      () async {
        late Map<String, dynamic> sent;
        final backend = ClaudeVlmBackend(
          const CloudVlmConfig(apiKey: 'k'),
          client: MockClient((request) async {
            sent = jsonDecode(request.body) as Map<String, dynamic>;
            return http.Response.bytes(
              utf8.encode(
                jsonEncode({
                  'stop_reason': 'end_turn',
                  'content': [
                    {'type': 'text', 'text': 'Над дверью вывеска «Аптека 24».'},
                  ],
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
        expect(sent['system'], cloudReadPrompt);
        expect(cloudPrompt(VlmTask.bus), contains('номер маршрута'));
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
        (await chain.describe(frame(VlmTask.read), 'a', Future.value()))['by'],
        'ocr',
      );
      lan = true;
      qwen.fail = false;
      expect(
        (await chain.describe(frame(VlmTask.read), 'b', Future.value()))['by'],
        'qwen',
      );
      claude.fail = false;
      expect(
        (await chain.describe(frame(VlmTask.bus), 'c', Future.value()))['by'],
        'claude',
      );
      claude.fail = true;
      lan = false;
      await expectLater(
        chain.describe(frame(VlmTask.describe), 'd', Future.value()),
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
  int calls = 0;
  Duration delay = Duration.zero;

  @override
  Future<Map<String, dynamic>> describe(
    VlmFrame frame,
    String requestId,
    Future<void> abort,
  ) async {
    calls++;
    await Future<void>.delayed(delay);
    if (fail) throw const CloudVlmException(0, 'network');
    return {'by': name, 'request_id': requestId};
  }

  @override
  Future<void> cancel(String requestId) async {}

  @override
  void dispose() {}
}
