/// Offline experiment only. Never imported by production navigation.
/// Track IDs/stability are supplied by a synthetic, annotated sequence.
/// Real temporal false positives must be measured before considering adoption.
class PersonConfirmationExperiment {
  final Map<int, (int firstMs, int lastMs, int observations)> _tracks = {};

  bool observe({
    required int trackId,
    required int milliseconds,
    required double confidence,
    bool stable = true,
  }) {
    if (!stable || !confidence.isFinite || confidence < .45 || confidence > 1) {
      _tracks.remove(trackId);
      return false;
    }
    final previous = _tracks[trackId];
    final current =
        previous == null ||
            milliseconds - previous.$2 > 1500 ||
            milliseconds <= previous.$2
        ? (milliseconds, milliseconds, 1)
        : (previous.$1, milliseconds, previous.$3 + 1);
    _tracks[trackId] = current;
    final requiredObservations = confidence < .60 ? 3 : 2;
    final requiredTimeMs = confidence >= .85
        ? 60
        : confidence < .60
        ? 240
        : 120;
    return current.$3 >= requiredObservations &&
        milliseconds - current.$1 >= requiredTimeMs;
  }
}
