import 'dart:math' as math;

import 'smart_scene_analyzer.dart';
import 'safety_diagnostics.dart';
import 'yolo_postprocessor.dart';

/// Visual observation, not a claim of collision risk or a movement instruction.
class SafetyAlert {
  const SafetyAlert({
    required this.key,
    required this.text,
    required this.priority,
    required this.observedAt,
    this.confidence = 0,
    this.firstResultAt,
    this.firstCameraAt,
    this.confirmedAt,
    this.riskScore = 0,
    this.distanceValidUntil,
    this.qualitativeText,
    this.identities = const [],
    this.detectedAtUs,
    this.decisionAtUs,
  });

  String get cooldownKey => cooldownKeys.first;
  List<String> get cooldownKeys => identities.isEmpty ? [key] : identities;
  final List<String> identities;
  final int? detectedAtUs, decisionAtUs;
  final String key;
  final String text;
  final int priority;
  final DateTime observedAt;
  final double confidence;
  final double riskScore;
  final DateTime? firstResultAt, firstCameraAt, confirmedAt;
  final DateTime? distanceValidUntil;
  final String? qualitativeText;
}

class _Rule {
  const _Rule(this.name, this.priority, [this.confidence = 0.55]);
  final String name;
  // Speech priority only. Never inferred from apparent box size.
  final int priority;
  final double confidence;
}

class _Box {
  const _Box(this.x1, this.y1, this.x2, this.y2);
  final double x1, y1, x2, y2;
  double get cx => (x1 + x2) / 2;
  double get cy => (y1 + y2) / 2;
  double get area => (x2 - x1) * (y2 - y1);

  double overlap(_Box other) {
    final intersection =
        math.max(0.0, math.min(x2, other.x2) - math.max(x1, other.x1)) *
        math.max(0.0, math.min(y2, other.y2) - math.max(y1, other.y1));
    return intersection / (area + other.area - intersection);
  }

  bool follows(_Box previous) {
    if (overlap(previous) >= 0.35) return true;
    final ratio = area / previous.area;
    // Permit modest movement of narrow poles and small objects, but not a
    // teleporting box or a large unexplained scale change.
    return ratio >= 0.5 &&
        ratio <= 2 &&
        (cx - previous.cx).abs() <= math.min(0.06, (x2 - x1) * 0.4) &&
        (cy - previous.cy).abs() <= math.min(0.06, (y2 - y1) * 0.4);
  }
}

class _Track {
  _Track(
    this.id,
    this.name,
    this.box,
    this.side,
    this.firstSeen,
    this.lastSeen,
    this.firstCameraAt,
    this.firstDetectionUs,
  );
  final int id;
  final String name;
  _Box box;
  String side;
  final DateTime firstSeen, firstCameraAt;
  final int firstDetectionUs;
  DateTime lastSeen;
  DateTime? confirmedAt;
  int frames = 1;
  int missed = 0;
}

/// Mobile adaptation of backend/safety_service.py. One shared policy is used
/// for offline and connected detections; server depth/UI/protocol stay intact.
class SafetyService {
  factory SafetyService({
    DateTime Function()? clock,
    SmartSceneAnalyzer? analyzer,
    SafetyDiagnostics? diagnostics,
  }) {
    final timeline = diagnostics ?? SafetyDiagnostics();
    return SafetyService._(
      clock ?? timeline.now,
      analyzer ?? SmartSceneAnalyzer(),
      timeline,
    );
  }
  SafetyService._(this._clock, this._analyzer, this.diagnostics);
  final SafetyDiagnostics diagnostics;

  void _event(
    String event,
    String reason, {
    String? name,
    int? trackId,
    int? priority,
  }) => diagnostics.emit(
    event,
    reason: reason,
    data: {
      'class_name': ?name,
      'track_id': ?trackId,
      if (priority != null) 'priority': WarningPriority.label(priority),
    },
  );
  final SmartSceneAnalyzer _analyzer;
  int _nextTrackId = 0;
  List<SafetyAlert> _scene = const [];
  String describeScene() {
    final now = _clock();
    final fresh = _scene
        .where(
          (a) =>
              !now.isBefore(a.observedAt) &&
              now.difference(a.observedAt) <= maxFrameGap,
        )
        .take(3);
    return fresh.isEmpty
        ? 'Нет свежих подтверждённых объектов'
        : 'На последнем обработанном кадре: ${fresh.map((a) => a.text).join('; ')}';
  }

  final DateTime Function() _clock;
  final List<_Track> _tracks = [];
  int _width = 0, _height = 0;
  static const confirmationFrames = 2;
  static const maxFrameGap = Duration(milliseconds: 1500);
  static const minConfirmationTime = Duration(milliseconds: 120);

  // Road, Building, Traffic sign and Pedestrian crosswalk are scene context,
  // not automatic obstacle warnings. A crosswalk never implies safe crossing.
  /// Russian name of a known obstacle class, or null for scene context.
  static String? spokenName(String className) {
    final name = className.trim().toLowerCase();
    return _rules[name == 'teraffic barrel' ? 'traffic barrel' : name]?.name;
  }

  /// Per-class confidence threshold used for warnings.
  static double? minConfidence(String className) =>
      _rules[className.trim().toLowerCase()]?.confidence;

  static const _rules = <String, _Rule>{
    'stairs': _Rule('лестница', 3, 0.60),
    'manhole': _Rule('люк', 3, 0.60),
    'car': _Rule('автомобиль', 2),
    'bus': _Rule('автобус', 2),
    'truck': _Rule('грузовик', 2),
    'motorcycle': _Rule('мотоцикл', 2),
    'bike': _Rule('велосипед', 2),
    'electrical pole': _Rule('столб', 2),
    'traffic cone': _Rule('дорожный конус', 2),
    'guard rail': _Rule('ограждение', 2),
    'traffic barrel': _Rule('дорожное ограждение', 2),
    'person': _Rule('человек', 1, 0.60),
    'dog': _Rule('собака', 1, 0.60),
    'tree': _Rule('дерево', 1, 0.60),
    'dustbin': _Rule('мусорный бак', 1),
    'bench': _Rule('скамейка', 1),
    'fire hydrant': _Rule('гидрант', 1),
    'plant pot': _Rule('цветочный горшок', 1),
    'electrical box': _Rule('электрический шкаф', 1),
    'chair': _Rule('стул', 1),
    'bicycle rack': _Rule('велосипедная стойка', 1),
  };

  void reset() {
    for (final track in _tracks) {
      _event('TRACK_LOST', 'SCENE_RESET', name: track.name, trackId: track.id);
    }
    _tracks.clear();
    _analyzer.reset();
    _scene = const [];
    _width = _height = 0;
  }

  List<SafetyAlert> evaluate({
    required Iterable<dynamic> detections,
    required int imageWidth,
    required int imageHeight,
    bool allowReliableDepth = false,
    double frameAgeMs = 0,
  }) {
    if (imageWidth <= 0 ||
        imageHeight <= 0 ||
        !frameAgeMs.isFinite ||
        frameAgeMs < 0 ||
        frameAgeMs > 1500) {
      for (final detection in detections.take(80)) {
        _event(
          'DETECTION_RECEIVED',
          'FRAME_REJECTED',
          name: detection is Map ? detection['class_name']?.toString() : null,
        );
        _event('WARNING_SUPPRESSED', 'STALE_FRAME');
      }
      reset();
      return const [];
    }
    if (_width != imageWidth || _height != imageHeight) reset();
    _width = imageWidth;
    _height = imageHeight;
    final now = _clock();
    final detectedAtUs = diagnostics.nowUs;
    final previous = List<_Track>.of(_tracks);
    _tracks.clear();
    final observations = <SceneObject>[];
    // Bounded work, even if a malformed server response contains huge lists.
    for (final detection in detections.take(80)) {
      if (detection is! Map) continue;
      var name = detection['class_name']?.toString().trim().toLowerCase() ?? '';
      final classId = detection['class_id'];
      if (name.isEmpty &&
          classId is int &&
          classId >= 0 &&
          classId < YoloPostprocessor.classNames.length) {
        name = YoloPostprocessor.classNames[classId].toLowerCase();
      }
      _event('DETECTION_RECEIVED', 'YOLO_RESULT', name: name);
      if (name == 'teraffic barrel') name = 'traffic barrel';
      final rule = _rules[name];
      final confidence = detection['confidence'];
      final raw = detection['bbox'];
      if (classId is int &&
          (classId < 0 ||
              classId >= YoloPostprocessor.classNames.length ||
              YoloPostprocessor.classNames[classId].toLowerCase() !=
                  (name == 'traffic barrel' ? 'teraffic barrel' : name))) {
        _event('DETECTION_FILTERED', 'CLASS_ID_MISMATCH', name: name);
        _event('WARNING_SUPPRESSED', 'OTHER', name: name);
        continue;
      }
      if (rule == null ||
          confidence is! num ||
          !confidence.isFinite ||
          confidence < rule.confidence ||
          confidence > 1 ||
          raw is! List ||
          raw.length != 4 ||
          raw.any((v) => v is! num || !v.isFinite)) {
        final reason =
            rule != null &&
                confidence is num &&
                confidence.isFinite &&
                confidence < rule.confidence
            ? 'LOW_CONFIDENCE'
            : 'OTHER';
        _event('DETECTION_FILTERED', reason, name: name);
        _event('WARNING_SUPPRESSED', reason, name: name);
        continue;
      }
      final x1 = (raw[0] as num).toDouble() / imageWidth;
      final y1 = (raw[1] as num).toDouble() / imageHeight;
      final x2 = (raw[2] as num).toDouble() / imageWidth;
      final y2 = (raw[3] as num).toDouble() / imageHeight;
      // Reject invalid/out-of-frame geometry rather than clamping an arbitrary
      // malformed box into an apparently stable obstacle.
      if (x1 < 0 || y1 < 0 || x2 > 1 || y2 > 1 || x2 <= x1 || y2 <= y1) {
        _event('DETECTION_FILTERED', 'INVALID_BOX', name: name);
        _event('WARNING_SUPPRESSED', 'OTHER', name: name);
        continue;
      }
      final box = _Box(x1, y1, x2, y2);
      // Duplicate boxes are not independent tracks.
      if (_tracks.any((t) => t.name == name && box.overlap(t.box) > .85)) {
        _event('WARNING_SUPPRESSED', 'DUPLICATE', name: name);
        continue;
      }
      _Track? match;
      var bestOverlap = -1.0;
      for (final track in previous) {
        final gap = now.difference(track.lastSeen);
        if (track.name != name ||
            gap.isNegative ||
            gap > maxFrameGap ||
            !box.follows(track.box)) {
          continue;
        }
        final overlap = box.overlap(track.box);
        if (overlap > bestOverlap) {
          match = track;
          bestOverlap = overlap;
        }
      }
      final _Track track;
      if (match != null) {
        previous.remove(match); // one-to-one matching of same-class objects
        track = match;
        track.missed = 0;
        track.side = _analyzer.side(box.cx, track.side);
        track.box = box;
        if (now.isAfter(track.lastSeen)) track.frames++;
        track.lastSeen = now;
      } else {
        track = _Track(
          ++_nextTrackId,
          name,
          box,
          _analyzer.side(box.cx),
          now,
          now,
          now.subtract(Duration(microseconds: (frameAgeMs * 1000).round())),
          diagnostics.nowUs,
        );
      }
      _tracks.add(track);
      if (track.frames < confirmationFrames ||
          now.difference(track.firstSeen) < minConfirmationTime) {
        _event(
          'WARNING_SUPPRESSED',
          'NOT_CONFIRMED',
          name: name,
          trackId: track.id,
        );
        continue;
      }
      if (track.confirmedAt == null) {
        _event(
          'TRACK_CONFIRMED',
          'STABLE_OBSERVATIONS',
          name: name,
          trackId: track.id,
        );
      }
      track.confirmedAt ??= now;
      final key = '$name:${track.side}';
      final position = switch (track.side) {
        'left' => 'Слева',
        'right' => 'Справа',
        _ => 'Впереди',
      };
      var text = '$position ${rule.name}';
      final qualitative = text;
      final distance = allowReliableDepth
          ? reliableDistance(detection, frameAgeMs: frameAgeMs)
          : null;
      // Central confirmed obstacles get P1. Only fresh reliable metric depth
      // supports P0 proximity; apparent box size never claims a distance.
      final priority = track.side == 'center'
          ? (distance != null && distance <= 1
                ? WarningPriority.p0.value
                : WarningPriority.p1.value)
          : (rule.priority >= 2
                ? WarningPriority.p2.value
                : WarningPriority.p3.value);
      _event(
        'RISK_EVALUATED',
        distance == null
            ? 'POSITION_WITHOUT_METRIC_DEPTH'
            : 'RELIABLE_METRIC_DEPTH',
        name: name,
        trackId: track.id,
        priority: priority,
      );
      if (distance != null && rule.priority < 3 && priority < 4) {
        text +=
            ', примерно ${distance.toStringAsFixed(1).replaceAll('.', ',')} метра';
      }
      final alert = SafetyAlert(
        key: key,
        text: text,
        priority: priority,
        identities: ['$name:track:${track.id}:${track.side}:$priority'],
        detectedAtUs: track.firstDetectionUs,
        decisionAtUs: diagnostics.nowUs,
        observedAt: now.subtract(
          Duration(microseconds: (frameAgeMs * 1000).round()),
        ),
        confidence: confidence.toDouble(),
        firstResultAt: track.firstSeen,
        firstCameraAt: track.firstCameraAt,
        confirmedAt: track.confirmedAt,
        qualitativeText: qualitative,
        distanceValidUntil: distance == null
            ? null
            : now.add(
                Duration(
                  microseconds:
                      ((1000 -
                                  frameAgeMs -
                                  (detection['distance_age_ms'] as num)) *
                              1000)
                          .round(),
                ),
              ),
      );
      observations.add(
        SceneObject(
          trackId: track.id,
          className: name,
          side: track.side,
          stability: track.frames,
          alert: alert,
        ),
      );
    }
    // Keep confirmed IDs across one partial-result dropout. No new observation
    // or confirmation is manufactured for an absent box.
    {
      _tracks.addAll(
        previous.where((track) {
          final age = now.difference(track.lastSeen);
          if (track.confirmedAt == null ||
              track.missed != 0 ||
              age.isNegative ||
              age > maxFrameGap) {
            _event(
              'TRACK_LOST',
              'EVIDENCE_EXPIRED',
              name: track.name,
              trackId: track.id,
            );
            return false;
          }
          track.missed++;
          return true;
        }),
      );
    }
    _scene = _analyzer.analyze(observations, now);
    for (final alert in _scene) {
      diagnostics.emit(
        'WARNING_CREATED',
        reason: 'CONFIRMED_RISK',
        data: {
          'message_id': alert.key,
          'priority': WarningPriority.label(alert.priority),
          'detection_to_decision_ms':
              (diagnostics.nowUs - (alert.detectedAtUs ?? detectedAtUs)) / 1000,
          'latest_result_to_decision_ms':
              (diagnostics.nowUs - detectedAtUs) / 1000,
        },
      );
    }
    return _scene;
  }

  /// Current server distance_m alone is experimental and is NOT sufficient.
  /// A future metric-depth provider must supply all this quality metadata.
  static double? reliableDistance(
    Map<dynamic, dynamic> detection, {
    double frameAgeMs = 0,
  }) {
    final distance = detection['distance_m'];
    final confidence = detection['distance_confidence'];
    final age = detection['distance_age_ms'];
    if (detection['distance_reliable'] != true ||
        !const [
          'sensor_metric',
          'calibrated_metric',
        ].contains(detection['distance_source']) ||
        distance is! num ||
        !distance.isFinite ||
        distance < 0.5 ||
        distance > 5 ||
        confidence is! num ||
        !confidence.isFinite ||
        confidence < 0.8 ||
        confidence > 1 ||
        age is! num ||
        !age.isFinite ||
        age < 0 ||
        !frameAgeMs.isFinite ||
        frameAgeMs < 0 ||
        age + frameAgeMs > 1000) {
      return null;
    }
    return distance.toDouble();
  }
}
