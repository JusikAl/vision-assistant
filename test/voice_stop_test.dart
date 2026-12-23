// Every usual way to say "stop" must stop, and nothing else may.
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:navisense/services/navigation/navigation_assistant.dart';
import 'package:navisense/services/navigation/place_category.dart';
import 'package:navisense/services/voice_command_handler.dart';
import 'package:navisense/services/voice_command_parser.dart';
import 'package:navisense/services/voice_command_router.dart';

VoiceCommand route(
  String raw, {
  List<String> alternatives = const [],
  String? free,
}) => (VoiceCommandRouter()..begin(1)).route(
  raw,
  session: 1,
  isFinal: true,
  alternatives: alternatives,
  freeText: free,
);

class _Route implements NavigationActions {
  @override
  bool guiding = true;
  @override
  Future<String> findNearest(PlaceQuery place) async => '';
  @override
  Future<String> startRoute() async => '';
  @override
  Future<String> stopRoute() async {
    guiding = false;
    return 'Маршрут отменён.';
  }
}

void main() {
  test('one word, two words and "пожалуйста"', () {
    for (final said in [
      'стоп',
      'останови',
      'остановить',
      'остановись',
      'остановитесь',
      'стой',
      'хватит',
      'закончи',
      'закончить',
      'Стоп, остановись!',
      'стоп стоп',
      'стоп остановить',
    ]) {
      expect(route(said), VoiceCommand.stop, reason: said);
      expect(VoiceCommandParser.parse(said), VoiceCommand.stop, reason: said);
    }
  });

  test('heard only without the grammar', () {
    expect(
      route('остановись почему', free: 'остановись пожалуйста'),
      VoiceCommand.stop,
    );
    expect(
      route('останови окружение', free: 'останови обнаружения'),
      VoiceCommand.stop,
    );
    expect(
      route('останови маршрут', free: 'останови маршрут'),
      VoiceCommand.stopRoute,
    );
    expect(
      route('останови маршрут', alternatives: ['останови маршрут', 'останови']),
      VoiceCommand.unknown,
    );
    expect(
      route('останови маршрут', free: 'останови машину'),
      VoiceCommand.unknown,
    );
    expect(route('', free: 'повтори'), VoiceCommand.repeat);
    expect(route('', free: 'помощь'), VoiceCommand.help);
  });

  test('negations, questions and other requests do not stop', () {
    for (final said in [
      'не останавливай',
      'не останавливайся',
      'не стоп',
      'не надо останавливаться',
      'как остановить',
      'останови машину',
      'где остановка',
      'я остановился здесь',
      'стоп начать',
      'выключи предупреждения',
      '',
    ]) {
      expect(route(said, free: said), isNot(VoiceCommand.stop), reason: said);
      expect(
        route('[unk]', free: said),
        isNot(VoiceCommand.stop),
        reason: said,
      );
    }
    expect(route('', free: 'выключи предупреждения'), VoiceCommand.unknown);
  });

  test('a doubtful second guess does not block it, an opposite one does', () {
    expect(
      route('стоп', alternatives: ['стоп', 'стоп как', '']),
      VoiceCommand.stop,
    );
    expect(
      route('останови', alternatives: ['останови', 'не останови']),
      VoiceCommand.unknown,
    );
    expect(
      route('закончить', alternatives: ['закончить', 'начать']),
      VoiceCommand.unknown,
    );
  });

  test('every grammar word for stop is in the native grammar', () {
    final kotlin = File(
      'android/app/src/main/kotlin/kz/navisense/app/VoskBridge.kt',
    ).readAsStringSync();
    for (final entry in VoiceCommandRouter.phrases.entries) {
      expect(kotlin, contains('"${entry.key}"'));
    }
  });

  test('it ends the route too', () async {
    final nav = _Route();
    var stops = 0;
    final handler = VoiceCommandHandler(
      start: () async => true,
      stop: () async => stops++,
      scene: LocalSceneDescription(() => ''),
      previousMessage: () => '',
      setWarnings: (_) {},
      navigation: nav,
    );
    expect(
      await handler.handle('остановись'),
      'Маршрут отменён. Обнаружение остановлено',
    );
    expect(await handler.handle('стоп'), 'Обнаружение остановлено');
    expect((nav.guiding, stops), (false, 2));
  });
}
