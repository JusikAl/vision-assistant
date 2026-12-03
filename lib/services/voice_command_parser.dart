import 'navigation/place_category.dart';

enum VoiceCommand {
  start,
  stop,
  describe,
  describeEnvironment,
  repeat,
  enableWarnings,
  disableWarnings,
  help,
  findPlace,
  startRoute,
  stopRoute,
  measureDistance,
  readText,
  whichBus,
  unknown,
}

/// Exact phrases avoid accidental substring commands and negated requests.
class VoiceCommandParser {
  static String normalize(String text) => text
      .toLowerCase()
      .replaceAll('ё', 'е')
      .replaceAll(RegExp(r'[^а-яa-z0-9\s]'), ' ')
      .replaceAll(RegExp(r'\s+'), ' ')
      .trim();

  /// Place requested by a [VoiceCommand.findPlace] phrase, if any.
  static PlaceCategory? place(String text) => placePhrases[_strip(text)];

  static String _strip(String text) =>
      normalize(text)
          .replaceFirst(RegExp(r'^(?:пожалуйста|джарвис) '), '')
          .replaceFirst(RegExp(r' пожалуйста$'), '');

  static VoiceCommand parse(String text) {
    final command = _strip(text);
    // ASR can repeat a complete phrase, e.g. "Остановить. Остановить."
    // Accept only an exact repetition covering EVERY token. Mixed requests,
    // negations and partial trailing phrases are never discarded or guessed.
    final words = command.split(' ');
    for (var size = 1; size <= words.length ~/ 2; size++) {
      if (words.length % size != 0) continue;
      var repeated = true;
      for (var i = size; i < words.length; i++) {
        if (words[i] != words[i % size]) {
          repeated = false;
          break;
        }
      }
      if (!repeated) continue;
      final intent = parse(words.take(size).join(' '));
      if (const {
        VoiceCommand.start,
        VoiceCommand.stop,
        VoiceCommand.describe,
        VoiceCommand.repeat,
      }.contains(intent)) {
        return intent;
      }
    }
    if (const {
      'стоп',
      'остановить',
      'останови',
      'закончи',
      'заверши обнаружение',
      'выключи камеру',
      'выключи детекцию',
      'останови детекцию',
      'остановить обнаружение',
    }.contains(command)) {
      return VoiceCommand.stop;
    }
    if (const {
      'начать',
      'начни',
      'запусти',
      'запустить',
      'включи камеру',
      'начать детекцию',
      'начни детекцию',
      'начни обнаружение',
      'начать обнаружение',
      'запустить обнаружение',
      'запусти обнаружение',
      'включи детекцию',
    }.contains(command)) {
      return VoiceCommand.start;
    }
    if (const {'опиши окружение', 'опиши обстановку'}.contains(command)) {
      return VoiceCommand.describeEnvironment;
    }
    if (const {
      'что впереди',
      'что передо мной',
      'что рядом',
      'что вокруг',
      'что ты видишь',
      'что видишь',
    }.contains(command)) {
      return VoiceCommand.describe;
    }
    if (const {
      'повтори',
      'повторить',
      'еще раз',
      'скажи снова',
    }.contains(command)) {
      return VoiceCommand.repeat;
    }
    if (const {
      'включи предупреждения',
      'включить предупреждения',
      'включи звук',
    }.contains(command)) {
      return VoiceCommand.enableWarnings;
    }
    if (const {
      'выключи предупреждения',
      'отключи предупреждения',
      'выключи звук',
    }.contains(command)) {
      return VoiceCommand.disableWarnings;
    }
    if (distancePhrases.contains(command)) return VoiceCommand.measureDistance;
    if (readTextPhrases.contains(command)) return VoiceCommand.readText;
    if (busPhrases.contains(command)) return VoiceCommand.whichBus;
    if (placePhrases.containsKey(command)) return VoiceCommand.findPlace;
    if (startRoutePhrases.contains(command)) return VoiceCommand.startRoute;
    if (stopRoutePhrases.contains(command)) return VoiceCommand.stopRoute;
    if (const {'помощь', 'команды', 'подсказка'}.contains(command)) {
      return VoiceCommand.help;
    }
    return VoiceCommand.unknown;
  }
}

/// Phrases asking for the distance to the object in front (Vosk grammar).
const distancePhrases = {
  'сколько до препятствия',
  'как далеко',
  'какое расстояние',
};

/// Phrases asking to read signs and labels (Vosk grammar).
const readTextPhrases = {'прочитай', 'прочти', 'что написано'};

/// Phrases asking for a bus route number (Vosk grammar).
const busPhrases = {'какой автобус', 'номер автобуса'};

/// Russian display labels for commands (UI, diagnostics, TalkBack).
const betaCommandLabels = <VoiceCommand, String>{
  VoiceCommand.start: 'Начать обнаружение',
  VoiceCommand.stop: 'Остановить обнаружение',
  VoiceCommand.describe: 'Что впереди',
  VoiceCommand.describeEnvironment: 'Описать окружение',
  VoiceCommand.repeat: 'Повторить',
  VoiceCommand.enableWarnings: 'Включить предупреждения',
  VoiceCommand.disableWarnings: 'Выключить предупреждения',
  VoiceCommand.help: 'Помощь',
  VoiceCommand.findPlace: 'Найти ближайшее место',
  VoiceCommand.startRoute: 'Вести по маршруту',
  VoiceCommand.stopRoute: 'Отменить маршрут',
  VoiceCommand.measureDistance: 'Расстояние до объекта',
  VoiceCommand.readText: 'Прочитать текст',
  VoiceCommand.whichBus: 'Номер автобуса',
  VoiceCommand.unknown: 'Команда не распознана',
};
