import 'dart:async';

import 'package:flutter_test/flutter_test.dart';
import 'package:flutter/services.dart';
import 'package:navisense/services/wake_word_service.dart';
import 'package:navisense/services/vosk_service.dart';

class FakeWakeBackend implements WakeWordBackend {
  final controller = StreamController<Map<String, dynamic>>.broadcast(
    sync: true,
  );
  int loads = 0, starts = 0, stops = 0;
  Completer<void>? loading;
  Object? failure;
  Object? startFailure, stopFailure;
  @override
  Stream<Map<String, dynamic>> get events => controller.stream;
  @override
  Future<Map<String, dynamic>> initialize() async {
    loads++;
    await loading?.future;
    if (failure != null) throw failure!;
    return {'sessions': 3, 'threshold': .88};
  }

  @override
  Future<void> start() async {
    starts++;
    if (startFailure != null) throw startFailure!;
  }

  final mutes = <bool>[];
  bool muteResult = true;
  @override
  Future<bool> mute(bool muted) async {
    mutes.add(muted);
    return muteResult;
  }

  @override
  Future<void> stop() async {
    stops++;
    if (stopFailure != null) throw stopFailure!;
  }
}

class SharedVoskBackend implements VoskBackend {
  final controller = StreamController<Map<String, dynamic>>.broadcast(
    sync: true,
  );
  int starts = 0, cancels = 0;
  @override
  Stream<Map<String, dynamic>> get events => controller.stream;
  @override
  Future<Map<String, dynamic>> initialize() async => {'load_ms': 1};
  @override
  Future<void> start(int session) async {
    starts++;
  }

  @override
  Future<void> stop() async {}
  @override
  Future<void> cancel() async {
    cancels++;
  }

  @override
  Future<void> dispose() async {}
}

void main() {
  test(
    'permission denial is not auto-retryable; microphone errors are',
    () async {
      final backend = FakeWakeBackend()
        ..startFailure = PlatformException(code: 'permission');
      final wake = WakeWordService(backend: backend);
      await wake.start(onDetected: () async {});
      expect(wake.retryableError, false);
      backend.startFailure = null;
      await wake.start(onDetected: () async {});
      backend.controller.add({'type': 'error', 'message': 'microphone failed'});
      expect(wake.retryableError, true);
      await wake.dispose();
      await backend.controller.close();
    },
  );
  test(
    'failed stop propagates but does not poison subsequent operations',
    () async {
      final backend = FakeWakeBackend();
      final wake = WakeWordService(backend: backend);
      await wake.start(onDetected: () async {});
      backend.stopFailure = StateError('stop failed');
      await expectLater(wake.stop(), throwsStateError);
      backend.stopFailure = null;
      await wake.start(onDetected: () async {});
      expect(wake.isListening, true);
      await wake.dispose();
      await backend.controller.close();
    },
  );
  test(
    'deduplicates starts and transfers once without stopping shared PCM',
    () async {
      final backend = FakeWakeBackend();
      final wake = WakeWordService(backend: backend);
      final command = Completer<void>();
      var activations = 0;
      Future<void> detected() {
        activations++;
        return command.future;
      }

      await Future.wait([
        wake.start(onDetected: detected),
        wake.start(onDetected: detected),
      ]);
      expect(backend.loads, 1);
      expect(backend.starts, 1);
      backend.controller.add({'type': 'detected', 'score': .9});
      backend.controller.add({'type': 'detected', 'score': .99});
      await Future<void>.delayed(Duration.zero);
      expect(activations, 1);
      expect(backend.stops, 0);
      expect(wake.isListening, false);
      command.complete();
      await Future<void>.delayed(Duration.zero);
      await wake.start(onDetected: detected);
      expect(backend.starts, 2);
      await wake.dispose();
      await backend.controller.close();
    },
  );

  test('stop during model loading prevents microphone acquisition', () async {
    final backend = FakeWakeBackend()..loading = Completer<void>();
    final wake = WakeWordService(backend: backend);
    final pending = wake.start(onDetected: () async {});
    await Future<void>.delayed(Duration.zero);
    await wake.stop();
    backend.loading!.complete();
    await pending;
    expect(backend.starts, 0);
    expect(wake.isListening, false);
    await wake.dispose();
    await backend.controller.close();
  });

  test(
    'model and microphone errors preserve manual fallback and can retry',
    () async {
      final backend = FakeWakeBackend()
        ..failure = StateError('SHA-256 mismatch');
      final wake = WakeWordService(backend: backend);
      final errors = <Object>[];
      await wake.start(onDetected: () async {}, onError: errors.add);
      expect(errors, hasLength(1));
      expect(wake.lastError, contains('кнопки управления'));
      expect(backend.starts, 0);
      backend.failure = null;
      await wake.start(onDetected: () async {}, onError: errors.add);
      expect(wake.isListening, true);
      backend.controller.add({'type': 'error', 'message': 'AudioRecord -3'});
      expect(wake.isListening, false);
      expect(errors, hasLength(2));
      await wake.dispose();
      await backend.controller.close();
    },
  );

  test(
    'OWW -> one Vosk session; critical TTS cancels recognition; idle rearms',
    () async {
      final backend = FakeWakeBackend();
      final decoder = SharedVoskBackend();
      final wake = WakeWordService(backend: backend);
      final vosk = VoskService(backend: decoder);
      String? result;
      await wake.start(
        onDetected: () async {
          result = await vosk.startListening();
        },
      );
      backend.controller.add({'type': 'detected', 'score': .88});
      await Future<void>.delayed(Duration.zero);
      await vosk
          .startListening(); // duplicate is rejected, original remains active
      expect(decoder.starts, 1);
      await wake.stop();
      await vosk.setSpeaking(true);
      await Future<void>.delayed(Duration.zero);
      expect(result, isNull);
      expect(vosk.isListening, false);
      await vosk.setSpeaking(false);
      await wake.start(onDetected: () async {});
      expect(wake.isListening, true);
      await wake.dispose();
      await vosk.dispose();
      await backend.controller.close();
      await decoder.controller.close();
    },
  );

  group('speech keeps the wake microphone', () {
    late FakeWakeBackend backend;
    late WakeWordService wake;
    setUp(() {
      backend = FakeWakeBackend();
      wake = WakeWordService(backend: backend);
    });
    tearDown(() async {
      await wake.dispose();
      await backend.controller.close();
    });

    test('a listening listener is muted, not stopped, and goes on', () async {
      await wake.start(onDetected: () async {});
      final handoff = WakeSpeechHandoff(wake);
      await handoff.begin(canMute: true);
      expect(handoff.muted, isTrue);
      expect(backend.mutes, [true]);
      expect(backend.stops, 0);
      expect(wake.isListening, isTrue);
      expect(await handoff.end(), isTrue, reason: 'no restart needed');
      expect(backend.mutes, [true, false]);
      expect(backend.starts, 1);
    });

    test('anything else is stopped and restarted as before', () async {
      await wake.start(onDetected: () async {});
      final handoff = WakeSpeechHandoff(wake);
      await handoff.begin(canMute: false); // e.g. a command is recognized
      expect(backend.mutes, isEmpty);
      expect(backend.stops, 1);
      expect(await handoff.end(), isFalse);

      // Not listening: nothing to mute.
      await handoff.begin(canMute: true);
      expect(backend.mutes, isEmpty);
      expect(backend.stops, 2);
      expect(await handoff.end(), isFalse);
    });

    test('a native refusal or failure falls back to stop', () async {
      await wake.start(onDetected: () async {});
      backend.muteResult = false; // e.g. the loop is handing off a command
      final handoff = WakeSpeechHandoff(wake);
      await handoff.begin(canMute: true);
      expect(handoff.muted, isFalse);
      expect(backend.stops, 1);
      expect(await handoff.end(), isFalse);
    });

    test('a listener that stopped during speech is restarted', () async {
      await wake.start(onDetected: () async {});
      final handoff = WakeSpeechHandoff(wake);
      await handoff.begin(canMute: true);
      backend.muteResult = false; // the native loop ended meanwhile
      expect(await handoff.end(), isFalse);
    });

    test('a detection hand-off is never muted', () async {
      await wake.start(
        onDetected: () => Completer<void>().future, // command in progress
      );
      backend.controller.add({'type': 'detected', 'score': .9});
      expect(await wake.muteForSpeech(true), isFalse);
      expect(backend.mutes, isEmpty);
    });
  });

  test('speech cancels the recognizer only during a session', () async {
    final decoder = SharedVoskBackend();
    final vosk = VoskService(backend: decoder);
    await vosk.setSpeaking(true);
    expect(decoder.cancels, 0, reason: 'a cancel would stop the wake loop');
    await vosk.setSpeaking(false);
    final pending = vosk.startListening();
    await Future<void>.delayed(Duration.zero);
    await vosk.setSpeaking(true);
    expect(decoder.cancels, 1);
    expect(await pending, isNull);
    await vosk.setSpeaking(false);
    await vosk.dispose();
    await decoder.controller.close();
  });
}
