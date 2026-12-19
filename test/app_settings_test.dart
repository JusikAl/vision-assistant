// Settings kept between launches and the notice when the app leaves the
// screen, in the real controller with the native side mocked.

import 'package:fake_async/fake_async.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:navisense/services/app_settings.dart';
import 'package:navisense/services/detection_watchdog.dart';
import 'package:navisense/services/live_detection_controller.dart';
import 'package:navisense/widgets/speech_speed_tile.dart';

/// Phone storage, speech engine and vibration motor.
class FakePhone {
  FakePhone(TestDefaultBinaryMessenger messenger) : _messenger = messenger {
    void mock(String name, Future<Object?> Function(MethodCall) handler) =>
        messenger.setMockMethodCallHandler(MethodChannel(name), handler);
    mock('navisense/settings', (call) async {
      if (call.method == 'read') return Map.of(stored);
      writes++;
      stored.addAll((call.arguments as Map).cast());
      return null;
    });
    mock('navisense/device', (call) async {
      if (call.method == 'vibrate') vibrations.add(call.arguments as Map);
      return true;
    });
    mock('flutter_tts', _tts);
    mock(
      'navigation/vosk',
      (call) async => switch (call.method) {
        'initialize' => {'load_ms': 1.0},
        'wakeInitialize' => {'sessions': 3},
        _ => null,
      },
    );
    for (final name in ['navigation/wake/events', 'navigation/vosk/events']) {
      messenger.setMockStreamHandler(
        EventChannel(name),
        MockStreamHandler.inline(onListen: (_, _) {}),
      );
    }
  }
  final TestDefaultBinaryMessenger _messenger;
  final stored = <String, Object?>{};
  final vibrations = <Map<Object?, Object?>>[];
  final spoken = <String>[], speech = <String>[];
  int writes = 0;

  Future<Object?> _tts(MethodCall call) async {
    switch (call.method) {
      case 'getVoices':
        return [
          {'name': 'local', 'locale': 'ru-RU', 'network_required': '0'},
        ];
      case 'setSpeechRate':
        speech.add('rate ${call.arguments}');
      case 'speak':
        final arguments = call.arguments;
        final text = '${arguments is Map ? arguments['text'] : arguments}';
        spoken.add(text);
        speech.add(text);
        await _messenger.handlePlatformMessage(
          'flutter_tts',
          const StandardMethodCodec().encodeMethodCall(
            const MethodCall('speak.onStart'),
          ),
          (_) {},
        );
    }
    return 1;
  }
}

Future<void> until(bool Function() done, String what) async {
  for (var i = 0; i < 400; i++) {
    if (done()) return;
    await Future<void>.delayed(const Duration(milliseconds: 10));
  }
  fail('timed out: $what');
}

void main() {
  final binding = TestWidgetsFlutterBinding.ensureInitialized();

  group('controller', () {
    late FakePhone phone;
    LiveDetectionController? live;
    setUp(() => phone = FakePhone(binding.defaultBinaryMessenger));

    Future<LiveDetectionController> launch() async {
      live?.dispose();
      final next = live = LiveDetectionController()..start();
      await until(() => next.ttsReady, 'speech is ready');
      return next;
    }

    tearDown(() async {
      live?.dispose();
      live = null;
      await Future<void>.delayed(const Duration(milliseconds: 50));
    });

    test('choices survive a restart, voice warnings come back on', () async {
      var app = await launch();
      expect(
        (
          app.briefWarnings,
          app.hapticsEnabled,
          app.offlineOnly,
          app.speechSpeed,
        ),
        (true, true, false, SpeechSpeed.normal),
      );
      expect(phone.speech, contains('rate 0.5'));
      expect(phone.writes, 0); // reading never writes

      app
        ..setBriefWarnings(false)
        ..setHapticsEnabled(false)
        ..setOfflineOnly(true)
        ..setVoiceEnabled(false)
        ..setSpeechSpeed(SpeechSpeed.fast);
      await until(() => phone.writes == 4, 'each choice is saved');

      phone.speech.clear();
      app = await launch();
      expect(
        (
          app.briefWarnings,
          app.hapticsEnabled,
          app.offlineOnly,
          app.speechSpeed,
        ),
        (false, false, true, SpeechSpeed.fast),
      );
      expect(app.lanLabel, contains('Сеть отключена'));
      expect(phone.speech.last, 'rate 0.65');
      expect(app.voiceEnabled, isTrue);
    });

    test('a new speed is heard at once in the confirmation', () async {
      final app = await launch();
      phone.speech.clear();
      app.setSpeechSpeed(SpeechSpeed.fastest);
      await until(() => phone.spoken.isNotEmpty, 'the confirmation');
      expect(phone.speech, ['rate 0.8', 'Скорость речи: очень быстрая.']);
    });

    test('leaving the screen during detection is said and felt once', () async {
      final app = await launch()
        ..running = true;
      app.handleLifecycle(AppLifecycleState.inactive);
      await Future<void>.delayed(const Duration(milliseconds: 50));
      expect(phone.spoken, isEmpty); // a notification shade or a dialog

      app
        ..handleLifecycle(AppLifecycleState.hidden)
        ..handleLifecycle(AppLifecycleState.paused);
      await until(() => phone.spoken.isNotEmpty, 'the notice');
      expect(phone.spoken, [DetectionWatchdog.backgroundMessage]);
      expect(phone.vibrations.single['alarm'], isTrue);
      expect(app.systemWarning, DetectionWatchdog.backgroundMessage);
      app.running = false;
    });

    test('voice off: the notice is only felt', () async {
      final app = await launch()
        ..setVoiceEnabled(false)
        ..running = true;
      app.handleLifecycle(AppLifecycleState.paused);
      await Future<void>.delayed(const Duration(milliseconds: 50));
      expect(phone.spoken, isEmpty);
      expect(phone.vibrations, hasLength(1));
      app.running = false;
    });

    test('without detection the app leaves silently', () async {
      final app = await launch();
      app.handleLifecycle(AppLifecycleState.paused);
      await Future<void>.delayed(const Duration(milliseconds: 50));
      expect(phone.spoken, isEmpty);
      expect(phone.vibrations, isEmpty);
    });
  });

  test('damaged or missing values become defaults', () {
    final settings = AppSettings.fromMap({
      'brief_warnings': 'no',
      'haptics': false,
      'speech_speed': 'warp',
    });
    expect(settings.toMap(), {
      'brief_warnings': true,
      'haptics': false,
      'offline_only': false,
      'speech_speed': 'normal',
    });
  });

  test('a background pause is not reported as a hang', () {
    fakeAsync((async) {
      final events = <WatchdogEvent>[];
      final watchdog = DetectionWatchdog(
        onEvent: events.add,
        clock: () => async.getClock(DateTime(2026)).now(),
      )..start();
      watchdog.suspend();
      async.elapse(const Duration(minutes: 5));
      watchdog.resultReceived(); // the last frame finished late
      expect(events, isEmpty);

      watchdog.resume();
      async.elapse(const Duration(seconds: 2));
      expect(events, isEmpty);
      watchdog
        ..resultReceived()
        ..resultReceived();
      expect(events, [WatchdogEvent.resumed]);

      // The camera did not come back: a real hang is still reported.
      watchdog
        ..suspend()
        ..resume();
      async.elapse(const Duration(seconds: 5));
      expect(events, [WatchdogEvent.resumed, WatchdogEvent.stalled]);

      // Stopped in the background: coming back must not start it.
      watchdog
        ..suspend()
        ..stop()
        ..resume();
      expect(watchdog.isRunning, isFalse);
    });
  });

  testWidgets('speech speed fits a narrow screen with a huge font', (
    tester,
  ) async {
    tester.view.physicalSize = const Size(320, 640);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    final semantics = tester.ensureSemantics();
    SpeechSpeed? chosen;
    await tester.pumpWidget(
      MaterialApp(
        home: MediaQuery(
          data: const MediaQueryData(textScaler: TextScaler.linear(2)),
          child: Scaffold(
            body: SpeechSpeedTile(
              value: SpeechSpeed.normal,
              onChanged: (speed) => chosen = speed,
            ),
          ),
        ),
      ),
    );
    // TalkBack reads the name and the value as one control.
    expect(
      find.bySemanticsLabel(RegExp(r'Скорость речи[\s\S]*Обычная')),
      findsOneWidget,
    );
    await tester.tap(find.text('Обычная'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Очень быстрая').last);
    await tester.pumpAndSettle();
    expect(chosen, SpeechSpeed.fastest);
    expect(tester.takeException(), isNull);
    semantics.dispose();
  });
}
