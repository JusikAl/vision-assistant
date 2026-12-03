/// Places the user can ask for by voice. Every phrase word must exist in the
/// offline Vosk model vocabulary (vosk-model-small-ru-0.22), see VoskBridge.kt.
enum PlaceCategory {
  magnum(query: 'Magnum', nominative: 'Магнум', nearest: 'Ближайший Магнум'),
  pharmacy(query: 'аптека', nominative: 'аптека', nearest: 'Ближайшая аптека'),
  busStop(
    query: 'остановка',
    nominative: 'остановка',
    nearest: 'Ближайшая остановка',
  ),
  store(
    query: 'продуктовый магазин',
    nominative: 'магазин',
    nearest: 'Ближайший магазин',
  );

  const PlaceCategory({
    required this.query,
    required this.nominative,
    required this.nearest,
  });

  /// Text sent to the 2GIS Places API `q` parameter.
  final String query;
  final String nominative;

  /// Sentence start, e.g. "Ближайшая аптека".
  final String nearest;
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
