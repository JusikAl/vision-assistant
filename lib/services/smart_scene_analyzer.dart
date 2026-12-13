import 'safety_service.dart';

/// Confirmed, individually evaluated tracker evidence; no raw YOLO input.
class SceneObject {
  const SceneObject({
    required this.trackId,
    required this.className,
    required this.side,
    required this.stability,
    required this.alert,
    this.group,
    this.rankDistance,
  });
  final int trackId, stability;
  final String className, side;
  final SafetyAlert alert;

  /// Shared word group of a brief warning ("obstacle", "vehicle"), or null
  /// when the object is named on its own (SafetyService.briefGroup). Objects
  /// of one group are merged per side, so the side is never lost.
  final String? group;

  /// Experimental monocular depth, meters (SafetyService.rankingDistance).
  /// It only orders objects of the same priority: never spoken, never a
  /// priority. Nearer objects come first.
  final double? rankDistance;

  double get score =>
      alert.priority * 100 +
      (side == 'center' ? 20 : 0) +
      alert.confidence * 10 +
      stability.clamp(0, 10) +
      (rankDistance == null ? 0 : (5 - rankDistance!).clamp(0, 5) * 3);
}

class SmartSceneAnalyzer {
  SmartSceneAnalyzer({
    this.leftBoundary = .35,
    this.rightBoundary = .65,
    this.hysteresis = .03,
  }) : assert(leftBoundary > 0 && leftBoundary < rightBoundary),
       assert(rightBoundary < 1),
       assert(hysteresis >= 0 && hysteresis < .15);
  final double leftBoundary, rightBoundary, hysteresis;
  final Map<int, SceneObject> _recent = {};
  final Map<String, DateTime> _wordingEvidence = {};
  final Map<String, (String, String, int)> _wording = {};

  String side(double x, [String? previous]) {
    if (previous == 'left' && x < leftBoundary + hysteresis) return 'left';
    if (previous == 'right' && x > rightBoundary - hysteresis) return 'right';
    if (previous == 'center' &&
        x >= leftBoundary - hysteresis &&
        x <= rightBoundary + hysteresis) {
      return 'center';
    }
    return x < leftBoundary
        ? 'left'
        : x > rightBoundary
        ? 'right'
        : 'center';
  }

  void reset() {
    _recent.clear();
    _wording.clear();
    _wordingEvidence.clear();
  }

  List<SafetyAlert> analyze(List<SceneObject> input, DateTime now) {
    bool fresh(SceneObject o) =>
        !now.isBefore(o.alert.observedAt) &&
        now.difference(o.alert.observedAt) <= SafetyService.maxFrameGap;
    final current = {for (final o in input.where(fresh)) o.trackId: o};
    // Tolerate one missed result in a partial scene, with original evidence age.
    final visible = <int, SceneObject>{
      if (current.isNotEmpty)
        for (final e in _recent.entries)
          if (fresh(e.value)) e.key: e.value,
      ...current,
    };
    _recent
      ..clear()
      ..addAll(current);
    final groups = <String, List<SceneObject>>{};
    for (final o in visible.values) {
      final key =
          o.alert.priority >= 4 ||
              o.className == 'stairs' ||
              o.className == 'manhole'
          ? '${o.className}:track:${o.trackId}'
          : o.group != null
          ? '${o.group}:${o.side}'
          : o.className;
      groups.putIfAbsent(key, () => []).add(o);
    }
    final wordingKeys = groups.entries.map((e) {
      final sorted = e.value.toList()
        ..sort((a, b) => b.score.compareTo(a.score));
      return '${e.key}:${sorted.map((o) => o.trackId).join(',')}';
    }).toSet();
    _wording.removeWhere((key, _) => !wordingKeys.contains(key));
    _wordingEvidence.removeWhere((key, _) => !wordingKeys.contains(key));
    final result = <SafetyAlert>[];
    for (final entry in groups.entries) {
      final members = entry.value..sort((a, b) => b.score.compareTo(a.score));
      final best = members.first;
      final a = best.alert;
      var text = a.text;
      var named = a.namedText;
      var position = _position(best.side);
      // "транспорт" is a collective noun: one word for one or several.
      final collective = best.group == 'vehicle';
      if (members.length > 1 && best.group != null) {
        // One group, one side (see the grouping key above). No distance: it
        // belonged to one member only.
        text =
            '$position '
            '${collective ? 'транспорт' : 'несколько препятствий'}';
        final names = {
          for (final o in members) SafetyService.spokenName(o.className),
        }.nonNulls;
        named = '$position ${names.join(', ')}';
      } else if (members.length > 1) {
        final noun = _plurals[best.className];
        final sides = members.map((o) => o.side).toSet();
        position = _position(sides.length == 1 ? sides.single : 'center');
        text = best.className == 'person' && members.length >= 5
            ? '$position группа людей'
            : '$position несколько ${noun ?? 'объектов класса ${best.className}'}';
        if (best.className == 'person' &&
            members.length < 5 &&
            sides.length > 1 &&
            members.where((o) => o.side == 'center').length == 1) {
          text += ', один по центру';
        }
      }
      // Require two distinct results before changing established group wording.
      // Never delay or reuse critical wording, or metric-distance updates.
      // A new side is never delayed either: the cooldown identity already has
      // it, so the old wording would be spoken again with the wrong side.
      final wordingKey =
          '${entry.key}:${members.map((o) => o.trackId).join(',')}';
      if (a.priority < 4 && !text.contains('метра')) {
        final old = _wording[wordingKey];
        if (old == null ||
            old.$1 == text ||
            !old.$1.startsWith(position) ||
            now.difference(_wordingEvidence[wordingKey]!) >
                SafetyService.maxFrameGap) {
          _wording[wordingKey] = (text, text, 0);
          _wordingEvidence[wordingKey] = members
              .map((o) => o.alert.observedAt)
              .reduce((x, y) => x.isBefore(y) ? x : y);
        } else {
          final count = old.$2 == text ? old.$3 + 1 : 1;
          _wording[wordingKey] = count >= 2
              ? (text, text, 0)
              : (old.$1, text, count);
          text = _wording[wordingKey]!.$1;
          if (count >= 2) _wordingEvidence[wordingKey] = a.observedAt;
        }
      }
      // Added after wording stabilization: the approach flag has its own
      // hysteresis, and its new identity already allows one more announcement.
      final approaching = members.where((o) => o.alert.approaching).length;
      final approachSuffix = approaching == 0
          ? ''
          : members.length == 1 || collective
          ? ', приближается'
          : approaching == members.length
          ? ', приближаются'
          : approaching == 1
          ? ', один приближается'
          : ', некоторые приближаются';
      text += approachSuffix;
      if (named != null) named += approachSuffix;
      result.add(
        SafetyAlert(
          identities: members.expand((o) => o.alert.cooldownKeys).toList(),
          detectedAtUs: a.detectedAtUs,
          decisionAtUs: a.decisionAtUs,
          // A brief group key ends with its side, which vibration follows.
          key:
              a.priority >= 4 ||
                  best.className == 'stairs' ||
                  best.className == 'manhole' ||
                  best.group != null
              ? entry.key
              : members.length > 1
              ? '${entry.key}:group'
              : a.key,
          text: text,
          priority: a.priority,
          observedAt: members
              .map((o) => o.alert.observedAt)
              .reduce((x, y) => x.isBefore(y) ? x : y),
          confidence: a.confidence,
          riskScore: best.score,
          firstResultAt: a.firstResultAt,
          firstCameraAt: a.firstCameraAt,
          confirmedAt: a.confirmedAt,
          distanceValidUntil: members.length == 1 ? a.distanceValidUntil : null,
          qualitativeText: members.length == 1 && a.qualitativeText != null
              ? '${a.qualitativeText}$approachSuffix'
              : null,
          approaching: approaching > 0,
          namedText: named,
          // A member carried over a missed result keeps its older frame.
          frameSeq: members
              .map((o) => o.alert.frameSeq)
              .nonNulls
              .fold<int?>(null, (x, y) => x == null || y > x ? y : x),
          evidence: [for (final o in members) ...o.alert.evidence],
        ),
      );
    }
    result.sort((a, b) {
      final score = b.riskScore.compareTo(a.riskScore);
      return score != 0 ? score : a.key.compareTo(b.key);
    });
    return List.unmodifiable(result);
  }

  static String _position(String side) => switch (side) {
    'left' => 'Слева',
    'right' => 'Справа',
    _ => 'Впереди',
  };

  static const _plurals = <String, String>{
    'person': 'человек',
    'chair': 'стульев',
    'car': 'автомобилей',
    'bus': 'автобусов',
    'truck': 'грузовиков',
    'motorcycle': 'мотоциклов',
    'bike': 'велосипедов',
    'dog': 'собак',
    'tree': 'деревьев',
    'dustbin': 'мусорных баков',
    'bench': 'скамеек',
    'fire hydrant': 'гидрантов',
    'plant pot': 'цветочных горшков',
    'electrical box': 'электрических шкафов',
    'bicycle rack': 'велосипедных стоек',
    'electrical pole': 'столбов',
    'traffic cone': 'дорожных конусов',
    'guard rail': 'ограждений',
    'traffic barrel': 'дорожных ограждений',
  };
}
