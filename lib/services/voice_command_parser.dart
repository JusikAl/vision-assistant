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

  /// A place named in free speech (Vosk without grammar): "найди кафе",
  /// "где ближайшая аптека", "веди в магазин". Null when the text does not
  /// ask for a place. Words before the request (wake-word residue) are ignored.
  static PlaceQuery? spokenPlace(String text) {
    final words = normalize(text.replaceAll('[unk]', ' '))
        .split(' ')
        .where((w) => w.isNotEmpty)
        .toList();
    final start = words.indexWhere(
      (w) => _searchWords.contains(w) || _leadWords.contains(w),
    );
    if (start < 0 || (start > 0 && words[start - 1] == 'не')) return null;
    var i = start + 1;
    if (_leadWords.contains(words[start])) {
      // "веди в аптеку", "отведи меня до остановки"; a bare "веди" is
      // the start-route command.
      if (i < words.length && const {'меня', 'нас'}.contains(words[i])) i++;
      if (i >= words.length || !_towards.contains(words[i])) return null;
      i++;
    }
    var end = words.length;
    while (i < end && _isFiller(words[i])) {
      i++;
    }
    while (end > i && _trailing.contains(words[end - 1])) {
      end--;
    }
    final rest = words.sublist(i, end);
    if (rest.isEmpty ||
        rest.length > 5 ||
        rest.every(_notAPlace.contains) ||
        rest.join().length < 2) {
      return null;
    }
    final query = rest.join(' ');
    if (query.length > 64) return null; // The website accepts up to 64.
    return _known[query] ?? SpokenPlace(query);
  }

  static const _searchWords = {'найди', 'найти', 'поищи', 'ищи', 'где'};
  static const _leadWords = {'веди', 'отведи', 'проведи', 'доведи'};
  static const _towards = {'в', 'во', 'до', 'к', 'ко'};
  static bool _isFiller(String w) =>
      w.startsWith('ближайш') ||
      w.startsWith('самы') ||
      const {
        'мне',
        'нам',
        'пожалуйста',
        'находится',
        'есть',
        'тут',
        'здесь',
        'какой',
        'какая',
        'какое',
        'какую',
        'нибудь',
        'найти',
        'найди',
      }.contains(w);
  static const _trailing = {
    'пожалуйста',
    'рядом',
    'поблизости',
    'недалеко',
    'здесь',
    'тут',
  };
  static const _notAPlace = {
    'я',
    'мы',
    'ты',
    'вы',
    'он',
    'она',
    'они',
    'это',
    'сейчас',
    'выход',
  };

  /// Free-speech forms of the categories with grammar phrases.
  static const _known = <String, PlaceCategory>{
    'магнум': PlaceCategory.magnum,
    'magnum': PlaceCategory.magnum,
    'аптека': PlaceCategory.pharmacy,
    'аптеку': PlaceCategory.pharmacy,
    'аптеки': PlaceCategory.pharmacy,
    'остановка': PlaceCategory.busStop,
    'остановку': PlaceCategory.busStop,
    'остановки': PlaceCategory.busStop,
    'магазин': PlaceCategory.store,
    'магазина': PlaceCategory.store,
  };

  static const _stopWords = {
    'стоп',
    'стой',
    'останови',
    'остановить',
    'остановись',
    'остановитесь',
    'закончи',
    'закончить',
    'хватит',
  };
  static const _cancelWords = {'отмени', 'отменить'};
  static const _routeWords = {'маршрут', 'маршрута', 'навигацию'};
  static const _detectionWords = {
    'обнаружение',
    'обнаружения',
    'детекцию',
    'камеру',
  };

  /// "стоп", "стоп остановись", "останови маршрут" → what to stop, or null.
  /// EVERY word must belong to the request, so "не останавливай" and "останови
  /// машину" stop nothing. A sound before it and "пожалуйста" are ignored.
  static VoiceCommand? spokenStop(String text) {
    final words = normalize(text)
        .split(' ')
        .where((w) => w.isNotEmpty && w != 'пожалуйста')
        .toList();
    if (words.length > 1 && const {'а', 'ну', 'нави'}.contains(words.first)) {
      words.removeAt(0);
    }
    if (words.isEmpty) return null;
    if (words.every(_stopWords.contains)) return VoiceCommand.stop;
    final what = words.removeLast();
    if (words.isEmpty) return null;
    if (_routeWords.contains(what)) {
      return words.every(
            (w) => _stopWords.contains(w) || _cancelWords.contains(w),
          )
          ? VoiceCommand.stopRoute
          : null;
    }
    return _detectionWords.contains(what) && words.every(_stopWords.contains)
        ? VoiceCommand.stop
        : null;
  }

  static String _strip(String text) =>
      normalize(text)
          .replaceFirst(RegExp(r'^(?:пожалуйста|джарвис) '), '')
          .replaceFirst(RegExp(r' пожалуйста$'), '');

  static VoiceCommand parse(String text) {
    final stop = spokenStop(text);
    if (stop != null) return stop;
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
      'заверши обнаружение',
      'выключи камеру',
      'выключи детекцию',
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
