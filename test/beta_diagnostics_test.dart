import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:navisense/services/beta_diagnostics.dart';
import 'package:navisense/services/voice_command_parser.dart';

void main() {
  test('the last crash is named, with library names only', () {
    final crash = LastCrash.parse({
      'supported': true,
      'kind': 'native',
      'time_ms': DateTime(2026, 12, 19, 22, 5).millisecondsSinceEpoch,
      'thread': 'JNA Cleaner',
      'message': 'Scudo ERROR: corrupted chunk header',
      'libraries': ['libc.so', '/data/app/secret/libvosk.so', 'libvosk.so'],
    })!;
    expect(
      crash.description,
      '19.12.2026 22:05; ошибка в библиотеке; поток JNA Cleaner; '
      'libc.so, libvosk.so; Scudo ERROR: corrupted chunk header',
    );
    final model = BetaDiagnostics();
    expect((model.snapshot['app'] as Map).containsKey('last_crash'), isFalse);
    model.lastCrash = crash;
    final report = jsonDecode(model.exportJson()) as Map;
    expect((report['app'] as Map)['last_crash']['thread'], 'JNA Cleaner');
    expect(model.exportJson(), isNot(contains('secret')));
    model.dispose();
  });
  test('no crash and an old phone are told apart', () {
    expect(LastCrash.parse({'supported': true})!.description, 'не было');
    expect(LastCrash.parse({'supported': false}), isNull);
    expect(LastCrash.parse({}), isNull);
    expect(LastCrash.parse({'supported': true, 'kind': 'java'})!.toJson(), {
      'kind': 'java',
    });
  });
  test('safety interruption is not counted as a missed wake', () {
    final model = BetaDiagnostics();
    model.beginTrial(
      expectedWake: true,
      expectedCommand: VoiceCommand.describe,
      condition: 'quiet',
      phrase: 'hey_navi',
    );
    model.interruptTrial('safety_warning');
    model.finishTrial();
    expect(model.trials.single['oww_result'], 'interrupted');
    expect(model.trials.single['vosk_result'], 'not_applicable');
    model.dispose();
  });
  test('report allowlists metadata, states, metrics and errors without free speech', () {
    final model = BetaDiagnostics();
    model.configure({
      'version_name': '0.1.0-beta.1',
      'version_code': 2,
      'android_sdk': 36,
      'abis': ['arm64-v8a', 'private-user-path'],
      'serial': 'SECRET_SERIAL',
      'model': 'SECRET_MODEL',
      'transcript': 'SECRET_SPEECH',
      'latitude': 42.0,
    });
    model.status('oww', 'listening');
    model.status('raw_text', 'SECRET_SPEECH');
    model.status('yolo', 'SECRET_STATUS');
    model.metric('vosk_compute_ms', 45);
    model.metric('transcript', 55);
    model.metric('vosk_audio_ms', double.nan);
    model.error('vosk', 'recognition_failed');
    model.error('vosk', 'SECRET_EXCEPTION');
    model.recognized(VoiceCommand.describe);
    final text = model.exportJson();
    expect(text, isNot(contains('SECRET')));
    expect(text, isNot(contains('private-user-path')));
    expect(model.snapshot['last_command'], 'describe');
    expect((model.snapshot['errors'] as List), hasLength(1));
    expect((model.snapshot['metrics'] as Map).keys, ['vosk_compute_ms']);
    expect(() => model.statuses['oww'] = 'bad', throwsUnsupportedError);
    model.dispose();
  });
  test('metrics, errors and voluntary trials remain bounded', () {
    final model = BetaDiagnostics();
    for (var i = 0; i < 250; i++) {
      model.metric('oww_inference_ms', i.toDouble());
      model.error('oww', 'audio_failed');
      model.beginTrial(
        expectedWake: false,
        expectedCommand: VoiceCommand.unknown,
        condition: 'quiet',
        phrase: 'ordinary',
      );
      model.finishTrial();
    }
    expect(
      ((model.snapshot['metrics'] as Map)['oww_inference_ms'] as Map)['n'],
      120,
    );
    expect(model.snapshot['errors'], hasLength(30));
    expect(model.trials, hasLength(100));
    expect(utf8.encode(model.exportJson()).length, lessThan(131072));
    model.dispose();
  });
  test('separates missed wake, false activation and incorrect recognition', () {
    final model = BetaDiagnostics();
    void begin(bool wake, [String phrase = 'hey_navi']) => model.beginTrial(
      expectedWake: wake,
      expectedCommand: VoiceCommand.describe,
      condition: 'quiet',
      phrase: phrase,
    );
    begin(true);
    model.wakeDetected();
    model.recognized(VoiceCommand.describe);
    model.finishTrial();
    begin(true);
    model.finishTrial();
    begin(false, 'hey_nadya');
    model.wakeDetected();
    model.wakeDetected();
    model.finishTrial();
    begin(true);
    model.wakeDetected();
    model.recognized(VoiceCommand.stop);
    model.finishTrial();
    expect(model.trials.map((t) => t['oww_result']), [
      'hit',
      'miss',
      'false_activation',
      'hit',
    ]);
    expect(model.trials.map((t) => t['vosk_result']), [
      'correct',
      'not_applicable',
      'not_applicable',
      'incorrect_or_missing',
    ]);
    expect(model.trials[2]['activation_count'], 2);
    expect(
      model.trials.first['attempt_to_activation_ms'],
      greaterThanOrEqualTo(0),
    );
    expect(model.trials.first.containsKey('started_ms'), false);
    model.dispose();
  });
}
