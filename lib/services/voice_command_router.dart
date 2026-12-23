import 'navigation/place_category.dart';
import 'voice_command_parser.dart';

/// One final result per current PTT session. No substring or fuzzy matching.
class VoiceCommandRouter {
  int? _session, _consumed;
  String? lastRejection;
  VoiceCommand primaryCandidate = VoiceCommand.unknown;

  /// Place of the last routed [VoiceCommand.findPlace].
  PlaceQuery? lastPlace;
  void begin(int session) {
    _session = session;
    _consumed = null;
  }

  void cancel() {
    _session = null;
  }

  static final phrases = <String, VoiceCommand>{
    'начать': VoiceCommand.start,
    'начни': VoiceCommand.start,
    'запусти': VoiceCommand.start,
    'закончить': VoiceCommand.stop,
    'останови': VoiceCommand.stop,
    'остановить': VoiceCommand.stop,
    'остановись': VoiceCommand.stop,
    'остановитесь': VoiceCommand.stop,
    'стоп': VoiceCommand.stop,
    'стой': VoiceCommand.stop,
    'хватит': VoiceCommand.stop,
    'повтори': VoiceCommand.repeat,
    'помощь': VoiceCommand.help,
    'что впереди': VoiceCommand.describe,
    'что передо мной': VoiceCommand.describe,
    'опиши окружение': VoiceCommand.describeEnvironment,
    'опиши обстановку': VoiceCommand.describeEnvironment,
    'что вокруг': VoiceCommand.describe,
    for (final phrase in placePhrases.keys) phrase: VoiceCommand.findPlace,
    for (final phrase in startRoutePhrases) phrase: VoiceCommand.startRoute,
    for (final phrase in stopRoutePhrases) phrase: VoiceCommand.stopRoute,
    for (final phrase in distancePhrases) phrase: VoiceCommand.measureDistance,
    for (final phrase in readTextPhrases) phrase: VoiceCommand.readText,
    for (final phrase in busPhrases) phrase: VoiceCommand.whichBus,
  };

  /// Commands accepted from [freeText]. The grammar has no phrase for some of
  /// them; switching warnings off is not here on purpose.
  static const _freeCommands = {
    VoiceCommand.stop,
    VoiceCommand.stopRoute,
    VoiceCommand.repeat,
    VoiceCommand.help,
  };

  /// An alternative that turns the request around: "не останови", "как
  /// остановить".
  static bool _opposite(String text) => const {
    'не',
    'нет',
    'как',
  }.contains(VoiceCommandParser.normalize(text).split(' ').first);

  /// "Стоп, остановись" and "останови маршрут" are not phrases of the grammar.
  static VoiceCommand? _command(String normalized) =>
      phrases[normalized] ?? VoiceCommandParser.spokenStop(normalized);

  VoiceCommand route(
    String raw, {
    required int session,
    required bool isFinal,
    Iterable<String> alternatives = const [],
    String? freeText,
  }) {
    lastRejection = null;
    primaryCandidate = VoiceCommand.unknown;
    lastPlace = null;
    if (!isFinal || session != _session || _consumed == session) {
      lastRejection = 'invalid_session';
      return VoiceCommand.unknown;
    }
    _consumed = session;
    final normalized = VoiceCommandParser.normalize(raw);
    final command = _command(normalized);
    primaryCandidate = command ?? VoiceCommand.unknown;
    // The grammar knows only a few places; the same audio decoded without it
    // ([freeText]) can name any place. It never overrides another command:
    // only an unknown result or a navigation phrase may become a search.
    if (freeText != null &&
        (command == null ||
            command == VoiceCommand.findPlace ||
            command == VoiceCommand.startRoute)) {
      final spoken = VoiceCommandParser.spokenPlace(freeText);
      if (spoken != null) {
        primaryCandidate = VoiceCommand.findPlace;
        lastPlace = spoken;
        return VoiceCommand.findPlace;
      }
    }
    if (command == null) {
      if (freeText != null) {
        final free = VoiceCommandParser.parse(freeText);
        if (_freeCommands.contains(free)) return primaryCandidate = free;
      }
      lastRejection = 'primary_unknown';
      return VoiceCommand.unknown;
    }
    // The grammar has no "машину" and hears "останови маршрут" instead: the
    // same audio without the grammar must say the same.
    if (freeText != null &&
        command == VoiceCommand.stopRoute &&
        !phrases.containsKey(normalized) &&
        VoiceCommandParser.spokenStop(freeText) != command) {
      lastRejection = 'free_text_differs';
      return VoiceCommand.unknown;
    }
    final place = placePhrases[normalized];
    // "Стоп" with a doubtful second guess ("стоп как", "") is still a stop:
    // asking to repeat it is worse than stopping.
    if (command == VoiceCommand.stop) {
      if (alternatives.any((text) {
        final other = _command(VoiceCommandParser.normalize(text));
        return _opposite(text) || (other != null && other != command);
      })) {
        lastRejection = 'alternatives_conflict';
        return VoiceCommand.unknown;
      }
      return command;
    }
    if (alternatives.any((text) {
      final other = VoiceCommandParser.normalize(text);
      return _command(other) != command || placePhrases[other] != place;
    })) {
      lastRejection = 'alternatives_conflict';
      return VoiceCommand.unknown;
    }
    lastPlace = place;
    return command;
  }
}
