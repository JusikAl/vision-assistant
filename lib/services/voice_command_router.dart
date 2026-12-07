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
    'стоп': VoiceCommand.stop,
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
    final command = phrases[normalized];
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
      lastRejection = 'primary_unknown';
      return VoiceCommand.unknown;
    }
    final place = placePhrases[normalized];
    if (alternatives.any((text) {
      final other = VoiceCommandParser.normalize(text);
      return phrases[other] != command || placePhrases[other] != place;
    })) {
      lastRejection = 'alternatives_conflict';
      return VoiceCommand.unknown;
    }
    lastPlace = place;
    return command;
  }
}
