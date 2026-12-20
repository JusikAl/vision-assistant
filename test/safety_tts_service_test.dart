import 'dart:async';

import 'package:flutter_tts/flutter_tts.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:navisense/services/safety_tts_service.dart';
import 'package:navisense/services/safety_diagnostics.dart';

class FakeTts extends FlutterTts {
  final spoken = <String>[];
  final events = <String>[];
  final requests = <Completer<dynamic>>[];
  int setups = 0, stops = 0, active = 0, maxActive = 0;
  Completer<void>? stopGate;
  bool resolveSpeakOnStop = true;
  bool hasOfflineVoice = true;
  int stopResult = 1;
  Object? stopError;
  @override
  Future<dynamic> setLanguage(String language) async {
    setups++;
    return 1;
  }

  @override
  Future<dynamic> get getVoices async => [
    {'name': 'network', 'locale': 'ru-RU', 'network_required': '1'},
    if (hasOfflineVoice)
      {'name': 'local', 'locale': 'ru-RU', 'network_required': '0'},
  ];
  @override
  Future<dynamic> setVoice(Map<String, String> voice) async {
    events.add('voice:${voice['name']}');
    return 1;
  }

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
    spoken.add(text);
    events.add('speak:$text');
    active++;
    if (active > maxActive) maxActive = active;
    final result = Completer<dynamic>();
    requests.add(result);
    return result.future;
  }

  void complete([int result = 1]) {
    active = 0;
    if (requests.isNotEmpty && !requests.last.isCompleted) {
      requests.last.complete(result);
    }
  }

  @override
  Future<dynamic> stop() async {
    stops++;
    events.add('stop:begin');
    await stopGate?.future;
    if (stopError != null) throw stopError!;
    active = 0;
    if (resolveSpeakOnStop &&
        requests.isNotEmpty &&
        !requests.last.isCompleted) {
      requests.last.complete(0);
    }
    events.add('stop:end');
    return stopResult;
  }
}

void main() {
  late FakeTts native;
  late SafetyTtsService service;
  late DateTime now;
  setUp(() {
    native = FakeTts();
    now = DateTime(2026);
    service = SafetyTtsService(
      tts: native,
      clock: () => now,
      diagnostics: SafetyDiagnostics(
        monotonicUs: () => now.difference(DateTime(2026)).inMicroseconds,
        sink: (_) {},
      ),
    );
  });
  SafetyAlert alert(String key, int priority) =>
      SafetyAlert(key: key, text: key, priority: priority, observedAt: now);

  void speechTest(String name, Future<void> Function(WidgetTester) body) {
    testWidgets(name, (tester) async {
      try {
        await body(tester);
      } finally {
        final gate = native.stopGate;
        if (gate != null && !gate.isCompleted) gate.complete();
        native.stopGate = null;
        await service.dispose();
        await tester.pump();
      }
    });
  }

  speechTest('distinct person positions do not share a class cooldown', (
    tester,
  ) async {
    service.onFrame([alert('person:left', 1)]);
    await tester.pump();
    native.complete();
    await tester.pump();
    service.onFrame([alert('person:group', 1)]);
    await tester.pump();
    service.onFrame([alert('person:right', 1)]);
    await tester.pump();
    expect(native.spoken, ['person:left', 'person:group']);
    native.complete();
    await tester.pump();
    expect(native.spoken.last, 'person:right');
  });

  speechTest('new critical track bypasses another track cooldown', (
    tester,
  ) async {
    service.onFrame([alert('stairs:track:1', 3)]);
    await tester.pump();
    native.complete();
    await tester.pump();
    service.onFrame([alert('stairs:track:1', 3), alert('stairs:track:2', 3)]);
    await tester.pump();
    expect(native.spoken, ['stairs:track:1', 'stairs:track:2']);
    expect(native.maxActive, 1);
  });

  speechTest(
    'voice operation defers information but critical warnings still speak',
    (tester) async {
      service.deferAlert = (priority) => priority == 1;
      service.onFrame([alert('person', 1)]);
      await tester.pump();
      expect(native.spoken, isEmpty);
      service.onFrame([alert('person', 1), alert('stairs', 3)]);
      await tester.pump();
      expect(native.spoken, ['stairs']);
    },
  );

  speechTest('repeated history does not accumulate repeat prefixes', (
    tester,
  ) async {
    final original = service.speakMessage('previous scene');
    await tester.pump();
    expect(service.lastSpokenText, 'previous scene');
    native.complete();
    await tester.pump();
    await original;
    final repeat = service.speakMessage(
      'repeat: previous scene',
      remember: false,
    );
    await tester.pump();
    expect(service.lastSpokenText, 'previous scene');
    native.complete();
    await tester.pump();
    await repeat;
  });

  speechTest('one offline voice, one engine, strongest alert first', (
    tester,
  ) async {
    service.onFrame([alert('person', 1), alert('stairs', 3), alert('car', 2)]);
    await tester.pump();
    expect(native.events.first, 'voice:local');
    expect(native.spoken, ['stairs']);
    native.complete();
    await tester.pump();
    expect(native.spoken, ['stairs', 'car']);
    native.complete();
    await tester.pump();
    expect(native.spoken.last, 'person');
    expect(native.setups, 1);
    expect(native.maxActive, 1);
  });

  speechTest('repeat suppressed during speech and until cooldown expires', (
    tester,
  ) async {
    service.onFrame([alert('stairs', 3)]);
    await tester.pump();
    for (var i = 0; i < 10; i++) {
      service.onFrame([alert('stairs', 3)]);
    }
    await tester.pump();
    expect(native.spoken, hasLength(1));
    native.complete();
    await tester.pump();
    now = now.add(const Duration(seconds: 11));
    await tester.pump(const Duration(seconds: 11));
    service.onFrame([alert('stairs', 3)]);
    await tester.pump();
    expect(native.spoken, hasLength(1));
    now = now.add(const Duration(seconds: 2));
    await tester.pump(const Duration(seconds: 2));
    service.onFrame([alert('stairs', 3)]);
    await tester.pump();
    expect(native.spoken, hasLength(2));
  });

  speechTest(
    'important warning interrupts scene description after native stop',
    (tester) async {
      final description = service.speakMessage('scene description');
      await tester.pump();
      native.stopGate = Completer<void>();
      service.onFrame([alert('stairs', 3)]);
      await tester.pump();
      expect(native.spoken, ['scene description']);
      native.stopGate!.complete();
      native.stopGate = null;
      await tester.pump();
      expect(native.spoken, ['scene description', 'stairs']);
      expect(
        native.events.indexOf('stop:end'),
        lessThan(native.events.indexOf('speak:stairs')),
      );
      // The interrupted reply is not lost: it continues after the warning.
      native.complete();
      await tester.pump();
      expect(native.spoken, [
        'scene description',
        'stairs',
        'scene description',
      ]);
      native.complete();
      await tester.pump();
      await description;
      expect(native.maxActive, 1);
    },
  );

  speechTest('VLM reply resumes from the interrupted sentence', (tester) async {
    const text = 'Впереди коридор. Слева дверь и стул. Справа стол у стены.';
    final description = service.speakMessage(text);
    await tester.pump();
    // The engine reports word progress inside the second sentence.
    native.progressHandler?.call(text, text.indexOf('стул'), 0, 'стул');
    service.onFrame([alert('stairs', 3)]);
    await tester.pump();
    expect(native.spoken.last, 'stairs');
    native.complete();
    await tester.pump();
    expect(native.spoken.last, 'Слева дверь и стул. Справа стол у стены.');
    native.complete();
    await tester.pump();
    await description;
    expect(service.isSpeaking, isFalse);
  });

  speechTest('critical warning beats a reply; normal warning waits for it', (
    tester,
  ) async {
    expect(service.replyPending, isFalse);
    final reply = service.speakMessage('reply');
    expect(service.replyPending, isTrue);
    await tester.pump();
    expect(service.replyPending, isTrue);
    service.onFrame([alert('car:left', 2)]);
    await tester.pump();
    expect(native.stops, 0, reason: 'NORMAL never cuts a reply');
    service.onFrame([alert('car:left', 2), alert('wall', 4)]);
    await tester.pump();
    expect(native.spoken, ['reply', 'wall']);
    expect(service.activePriority, SpeechPriority.critical);
    native.complete();
    await tester.pump();
    expect(native.spoken.last, 'reply'); // resumed before the P2 warning
    native.complete();
    await tester.pump();
    await reply;
    expect(service.replyPending, isFalse, reason: 'a warning is not a reply');
  });

  speechTest('long description is not cut by a fixed timeout', (tester) async {
    final long = List.filled(40, 'Слева стоит скамейка у стены.').join(' ');
    final reply = service.speakMessage(long);
    await tester.pump();
    // ~1200 characters: ~90 s of speech at rate 0.5, far over the old 30 s.
    await tester.pump(const Duration(seconds: 60));
    expect(native.stops, 0);
    expect(service.isSpeaking, isTrue);
    native.complete();
    await tester.pump();
    await reply;
    expect(service.lastError, isNull);
  });

  speechTest('hung engine is released by the length-scaled watchdog', (
    tester,
  ) async {
    final reply = service.speakMessage('short');
    await tester.pump();
    await tester.pump(
      SafetyTtsService.completionTimeoutFor('short', warning: false),
    );
    await tester.pump();
    await reply;
    expect(service.isSpeaking, isFalse);
    expect(service.lastError, contains('TimeoutException'));
    service.onFrame([alert('stairs', 3)]);
    await tester.pump();
    expect(native.spoken.last, 'stairs', reason: 'queue never stays blocked');
  });

  speechTest('engine error without completion frees the queue at once', (
    tester,
  ) async {
    native.resolveSpeakOnStop = false;
    final reply = service.speakMessage('broken');
    await tester.pump();
    native.errorHandler?.call('Error from TextToSpeech (speak) - -8');
    service.onFrame([alert('stairs', 3)]);
    await tester.pump();
    // No 30 s wait: the warning speaks at once, then the reply is retried.
    expect(native.spoken, ['broken', 'stairs']);
    native.complete();
    await tester.pump();
    expect(native.spoken, ['broken', 'stairs', 'broken']);
    native.complete();
    await tester.pump();
    await reply;
  });

  speechTest('identical reply is not queued twice', (tester) async {
    final first = service.speakMessage('Команда не распознана');
    final second = service.speakMessage('Команда не распознана');
    await tester.pump();
    native.complete();
    await tester.pump();
    await Future.wait([first, second]);
    expect(native.spoken, ['Команда не распознана']);
  });

  speechTest('microphone stays released across queued utterances', (
    tester,
  ) async {
    final changes = <bool>[];
    service.onSpeakingChanged = (value) async => changes.add(value);
    service.onFrame([alert('stairs', 3), alert('car', 2)]);
    await tester.pump();
    native.complete();
    await tester.pump();
    expect(native.spoken, ['stairs', 'car']);
    expect(changes, [true]);
    native.complete();
    await tester.pump();
    expect(changes, [true, false]);
  });

  speechTest('slow microphone release cannot hold back a warning', (
    tester,
  ) async {
    service.onSpeakingChanged = (value) async {
      if (value) await Completer<void>().future; // never acknowledges
    };
    service.onFrame([alert('stairs', 3)]);
    await tester.pump();
    expect(native.spoken, isEmpty);
    now = now.add(const Duration(milliseconds: 1000));
    service.onFrame([alert('stairs', 3)]);
    await tester.pump(SafetyTtsService.audioHandoffTimeout);
    expect(native.spoken, ['stairs']);
  });

  test('speech priorities map onto warning priorities', () {
    expect(
      SpeechPriority.ofWarning(WarningPriority.p0.value),
      SpeechPriority.critical,
    );
    expect(
      SpeechPriority.ofWarning(WarningPriority.p1.value),
      SpeechPriority.high,
    );
    expect(
      SpeechPriority.ofWarning(WarningPriority.p2.value),
      SpeechPriority.normal,
    );
    expect(
      SpeechPriority.ofWarning(WarningPriority.p3.value),
      SpeechPriority.low,
    );
  });

  test('resume offset is the start of the current sentence', () {
    const text = 'Один. Два три! Четыре';
    expect(SafetyTtsService.resumeOffset(text, 0, 0), 0);
    expect(SafetyTtsService.resumeOffset(text, 8, 0), 6);
    expect(SafetyTtsService.resumeOffset(text, text.length, 0), 15);
    expect(SafetyTtsService.resumeOffset(text, 2, 6), 6); // never goes back
  });

  speechTest(
    'low priority does not interrupt manual answer; warning can replace lower warning',
    (tester) async {
      final description = service.speakMessage('scene');
      await tester.pump();
      service.onFrame([alert('person', 1)]);
      await tester.pump();
      expect(native.stops, 0);
      native.complete();
      await tester.pump();
      await description;
      expect(native.spoken.last, 'person');
      service.onFrame([alert('person', 1), alert('car', 3)]);
      await tester.pump();
      expect(native.spoken.last, 'car');
      expect(native.maxActive, 1);
    },
  );

  speechTest('expired warning is never spoken after delayed stop', (
    tester,
  ) async {
    unawaited(service.speakMessage('scene'));
    await tester.pump();
    native.stopGate = Completer<void>();
    service.onFrame([alert('stairs', 3)]);
    await tester.pump();
    now = now.add(const Duration(milliseconds: 1900));
    await tester.pump(const Duration(milliseconds: 1900));
    native.stopGate!.complete();
    native.stopGate = null;
    await tester.pump();
    // The stale warning is never spoken; the interrupted reply continues.
    expect(native.spoken, ['scene', 'scene']);
    expect(native.spoken, isNot(contains('stairs')));
  });

  speechTest('disappeared or replaced scene cannot leave queued warnings', (
    tester,
  ) async {
    service.onFrame([alert('stairs', 3), alert('person', 1)]);
    await tester.pump();
    service.onFrame([]);
    await tester.pump();
    expect(native.spoken, ['stairs']);
    service.resetScene();
    service.onFrame([alert('stairs', 3)]);
    await tester.pump();
    expect(native.spoken, ['stairs']); // cooldown survives offline/online reset
  });

  speechTest(
    'stop clears jobs and restart reuses engine without hung speak future',
    (tester) async {
      native.resolveSpeakOnStop = false;
      service.onFrame([alert('stairs', 3)]);
      await tester.pump();
      await service.stop();
      await tester.pump();
      service.onFrame([alert('car', 2)]);
      await tester.pump();
      expect(native.spoken, ['stairs', 'car']);
      expect(native.setups, 1);
      expect(native.maxActive, 1);
    },
  );

  speechTest('only latest manual reply survives behind a warning', (
    tester,
  ) async {
    service.onFrame([alert('stairs', 3)]);
    await tester.pump();
    final old = service.speakMessage('old');
    final latest = service.speakMessage('latest');
    await old;
    native.complete();
    await tester.pump();
    expect(native.spoken, ['stairs', 'latest']);
    native.complete();
    await tester.pump();
    await latest;
  });

  speechTest('muting cancels automatic warnings but allows command replies', (
    tester,
  ) async {
    service.onFrame([alert('stairs', 3)]);
    await tester.pump();
    service.setEnabled(false);
    await tester.pump();
    service.onFrame([alert('car', 2)]);
    final reply = service.speakMessage('warnings disabled');
    await tester.pump();
    expect(native.spoken, ['stairs', 'warnings disabled']);
    native.complete();
    await tester.pump();
    await reply;
  });

  speechTest('missing offline voice never falls back to a network voice', (
    tester,
  ) async {
    native.hasOfflineVoice = false;
    service.onFrame([alert('stairs', 3)]);
    await tester.pump();
    expect(service.offlineVoiceReady, isFalse);
    expect(service.lastError, contains('offline Russian'));
    expect(native.spoken, isEmpty);
    for (var i = 0; i < 30; i++) {
      service.onFrame([alert('stairs', 3)]);
    }
    await tester.pump();
    expect(native.setups, 1); // no retry per frame
  });

  speechTest('started warning finishes even when its evidence expires', (
    tester,
  ) async {
    service.onFrame([alert('car', 2)]);
    await tester.pump();
    service.onFrame([]);
    await tester.pump();
    expect(native.stops, 0);
    now = now.add(const Duration(seconds: 2));
    await tester.pump(const Duration(seconds: 2));
    expect(native.stops, 0);
    expect(service.isSpeaking, isTrue);
    native.complete();
    await tester.pump();
    expect(service.isSpeaking, isFalse);
  });

  speechTest('old manual reply expires behind a sustained warning', (
    tester,
  ) async {
    service.onFrame([alert('stairs', 3)]);
    await tester.pump();
    final reply = service.speakMessage('old scene');
    for (var i = 0; i < 5; i++) {
      now = now.add(const Duration(seconds: 1));
      service.onFrame([alert('stairs', 3)]);
      await tester.pump(const Duration(seconds: 1));
    }
    await reply;
    native.complete();
    await tester.pump();
    expect(native.spoken, ['stairs']);
  });

  speechTest(
    'failed native stop blocks further audio and completes queued callers',
    (tester) async {
      service.onFrame([alert('stairs', 3)]);
      await tester.pump();
      final reply = service.speakMessage('queued');
      native.stopResult = 0;
      await service.stop();
      await tester.pump();
      await reply;
      await service.speakMessage('must not overlap');
      service.onFrame([alert('car', 2)]);
      await tester.pump();
      expect(native.spoken, ['stairs']);
      expect(service.offlineVoiceReady, isFalse);
    },
  );

  speechTest('detection-to-TTS confirms once and never awaits speech', (
    tester,
  ) async {
    final detections = [
      {
        'class_name': 'Car',
        'confidence': .9,
        'bbox': [10, 10, 30, 80],
      },
    ];
    expect(
      service.onDetections(
        detections: detections,
        imageWidth: 100,
        imageHeight: 100,
      ),
      isEmpty,
    );
    await tester.pump();
    now = now.add(const Duration(milliseconds: 300));
    expect(
      service.onDetections(
        detections: detections,
        imageWidth: 100,
        imageHeight: 100,
      ),
      hasLength(1),
    );
    await tester.pump();
    expect(native.spoken, ['Слева автомобиль']);
    for (var i = 0; i < 10; i++) {
      now = now.add(const Duration(milliseconds: 300));
      service.onDetections(
        detections: detections,
        imageWidth: 100,
        imageHeight: 100,
      );
      await tester.pump(const Duration(milliseconds: 300));
    }
    expect(native.spoken, hasLength(1));
    expect(native.maxActive, 1);
  });

  speechTest(
    'speech failure is visible and a subsequent successful reply recovers',
    (tester) async {
      final reply = service.speakMessage('first');
      await tester.pump();
      native.errorHandler?.call('synthesis failed');
      native.complete(0);
      await tester.pump();
      expect(service.offlineVoiceReady, isFalse);
      expect(service.lastError, isNotNull);
      // One automatic retry of the reply; a second error gives up.
      expect(native.spoken, ['first', 'first']);
      native.errorHandler?.call('synthesis failed again');
      await tester.pump();
      await reply;
      expect(native.spoken, ['first', 'first']);
      final recovered = service.speakMessage('retry');
      await tester.pump();
      native.complete();
      await tester.pump();
      await recovered;
      expect(service.offlineVoiceReady, isTrue);
      expect(service.lastError, isNull);
    },
  );
  speechTest('failed warning retries after short backoff, not full cooldown', (
    tester,
  ) async {
    service.onFrame([alert('stairs', 3)]);
    await tester.pump();
    native.complete(0);
    await tester.pump();
    service.onFrame([alert('stairs', 3)]);
    await tester.pump();
    expect(native.spoken, hasLength(1));
    now = now.add(const Duration(seconds: 3));
    service.onFrame([alert('stairs', 3)]);
    await tester.pump();
    expect(native.spoken, hasLength(2));
  });
  speechTest('audio ownership acquired before speak and released on stop', (
    tester,
  ) async {
    final gate = Completer<void>();
    final changes = <bool>[];
    service.onSpeakingChanged = (value) async {
      changes.add(value);
      if (value) await gate.future;
    };
    final message = service.speakMessage('test');
    await tester.pump();
    expect(changes, [true]);
    expect(native.spoken, isEmpty);
    gate.complete();
    await tester.pump();
    expect(native.spoken, ['test']);
    now = now.add(const Duration(milliseconds: 40));
    native.startHandler?.call();
    expect(service.lastResponseMs, 40);
    await service.stop();
    await tester.pump();
    await message;
    expect(changes, [true, false]);
  });
  speechTest('idle stop does not wait for disconnected Android TTS', (
    tester,
  ) async {
    await service.stop();
    expect(native.stops, 0);
    final reply = service.speakMessage('ready');
    await tester.pump();
    expect(native.spoken, ['ready']);
    native.complete();
    await tester.pump();
    await reply;
  });
  speechTest('warning expires while waiting for microphone release', (
    tester,
  ) async {
    final gate = Completer<void>();
    service.onSpeakingChanged = (speaking) async {
      if (speaking) await gate.future;
    };
    service.onFrame([alert('stairs', 3)]);
    await tester.pump();
    now = now.add(const Duration(milliseconds: 1900));
    // Advance the evidence clock without firing the expiry timer: freshness
    // must also be checked synchronously after the asynchronous audio handoff.
    gate.complete();
    await tester.pump();
    expect(native.spoken, isEmpty);
  });
  speechTest('distance expires during audio handoff but warning still speaks', (
    tester,
  ) async {
    final gate = Completer<void>();
    service.onSpeakingChanged = (speaking) async {
      if (speaking) await gate.future;
    };
    service.onFrame([
      SafetyAlert(
        key: 'car:center',
        text: 'Впереди автомобиль, примерно 2,5 метра',
        qualitativeText: 'Впереди автомобиль',
        distanceValidUntil: now.add(const Duration(milliseconds: 400)),
        priority: 2,
        observedAt: now,
      ),
    ]);
    await tester.pump();
    now = now.add(const Duration(milliseconds: 300));
    gate.complete();
    await tester.pump();
    expect(native.spoken, ['Впереди автомобиль']);
  });
  speechTest('approaching P0 downgraded to P1 cools down under its P1 key', (
    tester,
  ) async {
    final gate = Completer<void>();
    service.onSpeakingChanged = (speaking) async {
      if (speaking) await gate.future;
    };
    service.onFrame([
      SafetyAlert(
        key: 'car:center',
        text: 'Впереди автомобиль, примерно 2,5 метра',
        qualitativeText: 'Впереди автомобиль',
        distanceValidUntil: now.add(const Duration(milliseconds: 400)),
        priority: 4,
        observedAt: now,
        riskScore: 0.9,
        identities: const ['автомобиль:track:7:center:4:approaching'],
        approaching: true,
      ),
    ]);
    await tester.pump();
    now = now.add(const Duration(milliseconds: 300));
    gate.complete();
    await tester.pump();
    expect(native.spoken, ['Впереди автомобиль']);
    native.complete();
    await tester.pump();
    // The P0 alert is still visible and fresh: no immediate repeat.
    await tester.pump();
    expect(native.spoken, ['Впереди автомобиль']);
    // The next result has no metric depth, so the same track is P1 now: it
    // was just announced and must wait for its cooldown.
    now = now.add(const Duration(seconds: 1));
    service.onFrame([
      SafetyAlert(
        key: 'car:center',
        text: 'Впереди автомобиль',
        priority: 3,
        observedAt: now,
        identities: const ['автомобиль:track:7:center:3:approaching'],
        approaching: true,
      ),
    ]);
    await tester.pump();
    expect(native.spoken, ['Впереди автомобиль']);
  });
  speechTest('disappeared warning is discarded after microphone handoff', (
    tester,
  ) async {
    final gate = Completer<void>();
    service.onSpeakingChanged = (speaking) async {
      if (speaking) await gate.future;
    };
    service.onFrame([alert('stairs', 3)]);
    await tester.pump();
    service.onFrame([]);
    gate.complete();
    await tester.pump();
    expect(native.spoken, isEmpty);
  });
}
