// The test mode inside the real controller and speech service, with the
// native side (microphone, speech engine, files) replaced by channel mocks.
import 'dart:async';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:flutter_tts/flutter_tts.dart';
import 'package:navisense/core/safety_config.dart';
import 'package:navisense/services/geo_context/geo_zone_service.dart';
import 'package:navisense/services/live_detection_controller.dart';
import 'package:navisense/services/navigation/geo.dart';
import 'package:navisense/services/safety_tts_service.dart';
import 'package:navisense/services/test_session/boot_clock.dart';
import 'package:navisense/services/test_session/test_mode.dart';
import 'package:navisense/services/test_session/test_platform.dart';
import 'package:navisense/services/test_session/voice_command_log.dart';
import 'package:navisense/services/vlm_service.dart';
import 'package:navisense/widgets/test_panel.dart';

/// Android's voice bridge: one wake word and one command, then silence.
class FakeNative {
  FakeNative(this.messenger, this.base) {
    messenger
      ..setMockMethodCallHandler(const MethodChannel('navigation/vosk'), _vosk)
      ..setMockMethodCallHandler(const MethodChannel('flutter_tts'), _tts)
      ..setMockMethodCallHandler(
        const MethodChannel('navisense/test_session'),
        _session,
      )
      ..setMockStreamHandler(
        const EventChannel('navigation/wake/events'),
        MockStreamHandler.inline(onListen: (_, sink) => wake = sink),
      )
      ..setMockStreamHandler(
        const EventChannel('navigation/vosk/events'),
        MockStreamHandler.inline(onListen: (_, sink) => vosk = sink),
      );
  }
  final TestDefaultBinaryMessenger messenger;
  final Directory base;
  MockStreamHandlerEventSink? wake, vosk;
  bool enabled = true;
  String heard = '';
  int wakeStarts = 0;
  final spoken = <String>[], sessionCalls = <String>[];

  Future<Object?> _vosk(MethodCall call) async {
    switch (call.method) {
      case 'initialize':
        return {'load_ms': 1.0};
      case 'wakeInitialize':
        return {'sessions': 3};
      case 'wakeStart':
        wakeStarts++;
      case 'start':
        final session = (call.arguments as Map)['session'] as int;
        scheduleMicrotask(() {
          vosk!.success({'session': session, 'type': 'listening'});
          vosk!.success({
            'session': session,
            'type': 'final',
            'raw': '{"text": "$heard", "alternatives": [{"text": "$heard"}]}',
            'voiced_frames': heard.isEmpty ? 0 : 40,
            'audio_ms': 2000.0,
            'command_end_elapsed_ms': 777000,
            'final_elapsed_ms': 778000,
          });
        });
    }
    return null;
  }

  Future<Object?> _tts(MethodCall call) async {
    switch (call.method) {
      case 'getVoices':
        return [
          {'name': 'local', 'locale': 'ru-RU', 'network_required': '0'},
        ];
      case 'speak':
        final arguments = call.arguments;
        spoken.add('${arguments is Map ? arguments['text'] : arguments}');
        await messenger.handlePlatformMessage(
          'flutter_tts',
          const StandardMethodCodec().encodeMethodCall(
            const MethodCall('speak.onStart'),
          ),
          (_) {},
        );
        await Future<void>.delayed(const Duration(milliseconds: 20));
    }
    return 1;
  }

  Future<Object?> _session(MethodCall call) async {
    sessionCalls.add(call.method);
    return switch (call.method) {
      'readEnabled' => enabled,
      'directory' => base.path,
      'metadata' => {'model': 'mock'},
      _ => null,
    };
  }
}

Future<void> until(bool Function() done, String what) async {
  for (var i = 0; i < 400; i++) {
    if (done()) return;
    await Future<void>.delayed(const Duration(milliseconds: 10));
  }
  fail('timed out: $what');
}

class PanelPlatform extends TestPlatform {
  PanelPlatform(this.base);
  final Directory base;
  @override
  Future<Directory> directory() async => base;
  @override
  Future<Map<String, Object?>> metadata() async => {};
  @override
  Future<void> writeEnabled(bool value) async {}
}

class TraceTts extends FlutterTts {
  final pending = <Completer<dynamic>>[];
  @override
  Future<dynamic> setLanguage(String language) async => 1;
  @override
  Future<dynamic> get getVoices async => [
    {'name': 'local', 'locale': 'ru-RU', 'network_required': '0'},
  ];
  @override
  Future<dynamic> setVoice(Map<String, String> voice) async => 1;
  @override
  Future<dynamic> setQueueMode(int queueMode) async => 1;
  @override
  Future<void> setAudioAttributesForNavigation() async {}
  @override
  Future<dynamic> setSpeechRate(double rate) async => 1;
  @override
  Future<dynamic> setPitch(double pitch) async => 1;
  @override
  Future<dynamic> setVolume(double volume) async => 1;
  @override
  Future<dynamic> awaitSpeakCompletion(bool awaitCompletion) async => 1;
  @override
  Future<dynamic> speak(String text, {bool focus = false}) {
    startHandler?.call();
    final done = Completer<dynamic>();
    pending.add(done);
    return done.future;
  }

  @override
  Future<dynamic> stop() async => 1;
}

class OneAnswer implements VlmBackend {
  OneAnswer(this.sentences, {this.fail = false});
  final List<String> sentences;
  final bool fail;
  @override
  Future<Map<String, dynamic>> describe(
    VlmFrame frame,
    String requestId,
    Future<void> abort, {
    VlmSentenceSink? onSentence,
  }) async {
    if (fail) throw StateError('VLM HTTP 504');
    sentences.skip(1).forEach(onSentence ?? (_) {});
    return {
      'request_id': requestId,
      'status': 'success',
      'captured_at': frame.capturedAt.toUtc().toIso8601String(),
      'description': sentences.first,
    };
  }

  @override
  Future<void> cancel(String requestId) async {}
  @override
  void dispose() {}
}

void main() {
  final binding = TestWidgetsFlutterBinding.ensureInitialized();
  late Directory base;
  setUp(() => base = Directory.systemTemp.createTempSync('test_mode_live'));
  tearDown(() async {
    for (var i = 0; i < 20 && base.existsSync(); i++) {
      try {
        base.deleteSync(recursive: true);
      } on FileSystemException {
        await Future<void>.delayed(const Duration(milliseconds: 50));
      }
    }
  });

  group('controller', () {
    late FakeNative native;
    late LiveDetectionController live;

    Future<void> launch({required bool enabled}) async {
      native = FakeNative(binding.defaultBinaryMessenger, base)
        ..enabled = enabled;
      live = LiveDetectionController()..start();
      await until(() => native.wakeStarts > 0, 'the wake word listens');
      await until(() => live.wakeListening, 'the app knows it');
    }

    Future<void> say(String phrase) async {
      native.heard = phrase;
      final starts = native.wakeStarts;
      native.wake!.success({
        'type': 'detected',
        'score': .95,
        'elapsed_ms': 775000,
      });
      await until(
        () => native.wakeStarts > starts && live.wakeListening,
        'the command ended',
      );
    }

    tearDown(() async {
      live.dispose();
      await Future<void>.delayed(const Duration(milliseconds: 100));
    });

    test('wake word and command become one row with native times', () async {
      await launch(enabled: true);
      await until(() => live.testMode.enabled, 'the remembered switch');
      await say('что впереди');
      final row = live.testMode.session!.voice.rows.single;
      expect(native.spoken, ['Нет свежих данных с камеры']);
      expect(row.trigger, VoiceTrigger.wake);
      expect((row.wakeMs, row.cmdEndMs, row.finalMs), (775000, 777000, 778000));
      expect(
        (row.recognizedText, row.matchedCommand, row.source, row.error),
        ('что впереди', 'describe', 'none', ''),
      );
      expect(row.speechStartMs, isNotNull);
      expect(row.speechEndMs! - row.speechStartMs!, inInclusiveRange(10, 2000));
      expect(live.testMode.toMark, same(row));

      // The wake word fired, nothing followed.
      await say('');
      final silent = live.testMode.session!.voice.rows.last;
      expect((silent.error, silent.matchedCommand), ('no_command', ''));

      // Nobody can answer: the reason is in the row.
      await say('опиши окружение');
      final failed = live.testMode.session!.voice.rows.last;
      expect(
        (failed.matchedCommand, failed.source, failed.error),
        ('describeEnvironment', 'none', 'vlm_unreachable'),
      );
      expect(live.testMode.session!.loggingErrors, 0);
    });

    test('the button only checks recognition and says so on screen', () async {
      await launch(enabled: false);
      native.heard = 'что впереди';
      await live.activateVoiceCommand();
      expect(live.lastVoiceAction!['executed'], isFalse);
      expect(live.recognizedVoiceText, contains('не выполнено'));
      expect(live.recognizedVoiceText, contains('«Эй, Нави»'));
      expect(native.spoken, isEmpty);
    });

    test('switched off: the same speech and no files', () async {
      await launch(enabled: false);
      await say('что впереди');
      expect(native.spoken, ['Нет свежих данных с камеры']);
      expect(live.testMode.enabled, isFalse);
      expect(live.testMode.session, isNull);
      expect(native.sessionCalls, ['readEnabled']);
      expect(base.listSync(), isEmpty);
    });
  });

  test('every phrase reports one start and how it ended', () async {
    final tts = TraceTts();
    final service = SafetyTtsService(tts: tts);
    final trace = <String>[];
    service.onSpeechTrace = (t) => trace.add(
      '${t.started ? 'start' : t.reason} ${t.text}'
      '${t.alert == null ? '' : ' !'}${t.owner == null ? '' : ' *'}',
    );
    final tracks = <(bool, String)>[];
    service.onTrack = (confirmed, name, id, threshold, confidence) =>
        tracks.add((confirmed, name));
    final reply = service.speakMessage('Ответ на команду', owner: Object());
    await until(() => tts.pending.length == 1, 'the reply plays');
    final stairs = [
      {
        'class_name': 'stairs',
        'confidence': .9,
        'bbox': [40.0, 40.0, 60.0, 60.0],
      },
    ];
    for (var i = 0; i < 2; i++) {
      service.onDetections(
        detections: stairs,
        imageWidth: 100,
        imageHeight: 100,
      );
      await Future<void>.delayed(const Duration(milliseconds: 150));
    }
    await until(() => tts.pending.length == 2, 'the warning cuts in');
    tts.pending[1].complete(1);
    await until(() => tts.pending.length == 3, 'the reply resumes');
    tts.pending[2].complete(1);
    await reply;
    expect(trace, [
      'start Ответ на команду *',
      'interrupted Ответ на команду *',
      'start Впереди лестница !',
      'completed Впереди лестница !',
      'completed Ответ на команду *',
    ]);
    expect(tracks, [(false, 'stairs'), (true, 'stairs')]);
    await service.dispose();
  });

  test('request, first sentence and failure of a description', () async {
    Future<List<String>> run(VlmBackend backend) async {
      final trace = <String>[];
      final service = VlmService(
        backend: backend,
        capture: () async => VlmFrame(Uint8List.fromList([1]), DateTime.now()),
        speak: (text, owner, isCurrent) async => trace.add('speak'),
        cancelSpeech: (_) {},
      )..onTrace = (moment, {error}) => trace.add(moment);
      await service.describe();
      service.dispose();
      return trace;
    }

    const one = 'Справа вход в магазин.', two = 'Слева стоит скамейка.';
    expect(await run(OneAnswer([one])), ['request', 'sentence', 'speak']);
    expect((await run(OneAnswer(['$one $two', one, two]))).take(3), [
      'request',
      'sentence',
      'speak',
    ]);
    expect(await run(OneAnswer([one], fail: true)), [
      'request',
      'error',
      'speak',
    ]);
  });

  testWidgets('the tester marks zones and commands', (tester) async {
    tester.view.physicalSize = const Size(1080, 2400);
    tester.view.devicePixelRatio = 2.625;
    addTearDown(tester.view.reset);
    final mode = TestMode(
      platform: PanelPlatform(base),
      clock: BootClock.fake(() => 1000),
    );
    addTearDown(mode.dispose);
    await tester.runAsync(() => mode.setEnabled(true));
    Future<void> show() => tester.pumpWidget(
      MaterialApp(
        home: Scaffold(
          body: SingleChildScrollView(
            child: ListenableBuilder(
              listenable: mode,
              builder: (_, _) => TestPanel(mode: mode, running: true),
            ),
          ),
        ),
      ),
    );
    await show();
    expect(find.text('Распознано верно'), findsNothing);
    for (final label in [
      'Переход',
      'Остановка',
      'Вход',
      'Проезжая часть',
      'Прочее',
    ]) {
      await tester.tap(find.text(label));
      await tester.pump();
    }
    expect(mode.session!.marks.rows, 5);
    expect(mode.lastMark, GeoZone.other);

    void command(String text) => mode
      ..voiceBegin(fromWake: true)
      ..voiceRecognized(text)
      ..voiceFinish();
    command('стоп');
    await tester.pump();
    await tester.tap(find.text('Распознано верно'));
    await tester.pump();
    expect(find.text('Распознано верно'), findsNothing);

    command('стоп');
    await tester.pump();
    await tester.tap(find.text('Неверно'));
    await tester.pump();
    await tester.tap(find.text('что впереди'));
    await tester.pump();

    command('веди');
    await tester.pump();
    await tester.enterText(find.byType(TextField), 'найди аптеку');
    await tester.tap(find.text('Неверно'));
    await tester.pump();
    expect(find.byType(TextField), findsNothing);

    command('');
    await tester.pump();
    expect(
      tester.widget<TextField>(find.byType(TextField)).controller!.text,
      isEmpty,
    );
    await tester.tap(find.text('Я не звал: сработало само'));
    await tester.pump();
    await tester.ensureVisible(find.text('Сказал «Эй, Нави» — не сработало'));
    await tester.tap(find.text('Сказал «Эй, Нави» — не сработало'));
    await tester.pump();
    expect(
      [
        for (final r in mode.session!.voice.rows)
          (r.correct, r.saidText, r.falseWake, r.trigger.name),
      ],
      [
        (true, 'стоп', false, 'wake'),
        (false, 'что впереди', false, 'wake'),
        (false, 'найди аптеку', false, 'wake'),
        (null, '', true, 'wake'),
        (null, '', false, 'missed'),
      ],
    );
    // Export waits for Stop.
    expect(
      tester
          .widget<OutlinedButton>(
            find.ancestor(
              of: find.text('Экспорт сессии'),
              matching: find.byWidgetPredicate((w) => w is OutlinedButton),
            ),
          )
          .enabled,
      isFalse,
    );
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox());
    // File writes finish in real time, their callbacks in the test's time.
    unawaited(mode.session!.close());
    for (var i = 0; i < 20; i++) {
      await tester.runAsync(
        () => Future<void>.delayed(const Duration(milliseconds: 10)),
      );
      await tester.pump();
    }
  });

  testWidgets('zone and phrase over the camera', (tester) async {
    Future<void> show(ZoneEstimate zone, {String? error}) => tester.pumpWidget(
      MaterialApp(
        home: Center(
          child: SizedBox(
            width: 200,
            height: 350,
            child: TestOverlay(
              zone: zone,
              zoneError: error,
              running: true,
              frameSeq: 12,
              mode: 'uniform',
              phrase: 'Впереди лестница',
            ),
          ),
        ),
      ),
    );
    await show(
      const ZoneEstimate(
        zone: GeoZone.roadway,
        reason: ZoneReason.map,
        position: LatLng(1, 2),
        accuracyM: 4.6,
        fixAgeMs: 900,
      ),
    );
    expect(find.text('Проезжая часть'), findsOneWidget);
    expect(find.text('«Впереди лестница»'), findsOneWidget);
    expect(find.textContaining('GPS ±5 м'), findsOneWidget);
    await show(
      const ZoneEstimate(zone: GeoZone.other, reason: ZoneReason.noData),
      error: 'Bad state: outside the saved map area',
    );
    expect(find.textContaining('вне сохранённой карты'), findsOneWidget);
  });
}
