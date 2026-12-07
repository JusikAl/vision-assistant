/// What to search in 2GIS: a known category or anything the user said.
abstract interface class PlaceQuery {
  /// Text sent to the 2GIS Places API `q` parameter.
  String get query;

  /// Said back to the user, e.g. "аптека" or "кафе".
  String get spoken;
}

/// Places with fixed phrases in the Vosk grammar. Every phrase word must exist
/// in the offline Vosk model vocabulary (vosk-model-small-ru-0.22), see
/// VoskBridge.kt. Other places come from free speech as [SpokenPlace].
enum PlaceCategory implements PlaceQuery {
  magnum(query: 'Magnum', nominative: 'Магнум', nearest: 'Ближайший Магнум'),
  pharmacy(query: 'аптека', nominative: 'аптека', nearest: 'Ближайшая аптека'),
  busStop(
    query: 'остановка',
    nominative: 'остановка',
    nearest: 'Ближайшая остановка',
  ),
  // Any shop, as in the 2GIS app; "продуктовый магазин" can be asked for.
  store(query: 'магазин', nominative: 'магазин', nearest: 'Ближайший магазин');

  const PlaceCategory({
    required this.query,
    required this.nominative,
    required this.nearest,
  });

  @override
  final String query;
  final String nominative;

  /// Sentence start, e.g. "Ближайшая аптека".
  final String nearest;

  @override
  String get spoken => nominative;
}

/// A place named in free speech: "найди кафе" -> query "кафе".
class SpokenPlace implements PlaceQuery {
  const SpokenPlace(this.query);

  @override
  final String query;

  @override
  String get spoken => query;

  @override
  bool operator ==(Object other) =>
      other is SpokenPlace && other.query == query;

  @override
  int get hashCode => query.hashCode;

  @override
  String toString() => 'SpokenPlace($query)';
}

/// Exact voice phrases (normalized, see VoiceCommandParser.normalize).
const placePhrases = <String, PlaceCategory>{
  'найди ближайший магнум': PlaceCategory.magnum,
  'где ближайший магнум': PlaceCategory.magnum,
  'найди ближайшую аптеку': PlaceCategory.pharmacy,
  'где ближайшая аптека': PlaceCategory.pharmacy,
  'найди ближайшую остановку': PlaceCategory.busStop,
  'где ближайшая остановка': PlaceCategory.busStop,
  'найди ближайший магазин': PlaceCategory.store,
  'где ближайший магазин': PlaceCategory.store,
};

const startRoutePhrases = {'веди'};
// No phrase may start with an existing command word ("стоп ..."): VoskBridge
// would then wait for a continuation after a bare safety-critical "стоп".
const stopRoutePhrases = {'отмени маршрут', 'закончи маршрут'};
