import 'dart:convert';
import 'dart:io';
import 'dart:math' as math;

import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart' show AssetBundle;

/// Type of place around the user, from map objects within [GeoConfig.radiusM]
/// of the GPS position. Without GPS or map data it is always [other].
enum GeoZone {
  crossing,
  roadway,
  stop,
  entrance,
  other;

  static GeoZone parse(Object? value) =>
      GeoZone.values.firstWhere((z) => z.name == value, orElse: () => other);

  String get spoken => switch (this) {
    crossing => 'переход',
    roadway => 'проезжая часть',
    stop => 'остановка',
    entrance => 'вход в здание',
    other => 'прочее',
  };
}

/// How the per-class warning threshold is chosen.
enum ThresholdMode {
  /// tau(c): one threshold per class everywhere.
  uniform,

  /// tau(c, z) = max(decode, tau(c) - delta(c, z)) near roads, crossings,
  /// stops and building entrances.
  geo;

  String get jsonName => this == uniform ? 'uniform' : 'geo';
}

/// What [ThresholdMode.geo] changes for a dangerous class in a dangerous
/// zone (the pairs of [GeoConfig.lowered]). One flag in the config file
/// (`geo.strategy`), read the same way by tool/safety_config.py.
enum GeoStrategy {
  /// tau(c, z) = max(decode, tau(c) - delta): a lower threshold. Where tau(c)
  /// already equals the decode floor nothing changes.
  threshold,

  /// tau(c) unchanged, but the track is confirmed after
  /// [GeoConfig.zoneConfirmationFrames] results (1) with no minimum time,
  /// instead of two results at least 120 ms apart.
  confirm;

  static GeoStrategy parse(Object? value) => switch (value) {
    null || 'threshold' => threshold,
    'confirm' => confirm,
    _ => throw FormatException('Unknown geo strategy $value'),
  };
}

@immutable
class GeoConfig {
  const GeoConfig({
    required this.radiusM,
    required this.delta,
    required this.zonePriority,
    required this.lowered,
    required this.queryInterval,
    required this.queryMoveM,
    required this.fetchMarginM,
    required this.maxFixAge,
    required this.maxGpsAccuracyM,
    required this.maxDataAge,
    this.strategy = GeoStrategy.threshold,
    this.zoneConfirmationFrames = 1,
  });

  final double radiusM, delta, queryMoveM, fetchMarginM, maxGpsAccuracyM;
  final List<GeoZone> zonePriority;

  /// Zone -> classes whose threshold is lowered by [delta] there.
  final Map<GeoZone, Set<String>> lowered;
  final Duration queryInterval, maxFixAge, maxDataAge;
  final GeoStrategy strategy;

  /// Results that confirm a track of a dangerous pair in [GeoStrategy.confirm].
  final int zoneConfirmationFrames;

  factory GeoConfig.fromJson(Map<String, dynamic> json) {
    final priority = [
      for (final name in json['zone_priority'] as List) GeoZone.parse(name),
    ];
    if (priority.toSet().length != GeoZone.values.length) {
      throw const FormatException('zone_priority must list every zone once');
    }
    final zoneFrames = (json['zone_confirmation_frames'] as num?)?.toInt() ?? 1;
    if (zoneFrames < 1 || zoneFrames > 2) {
      throw const FormatException('zone_confirmation_frames must be 1 or 2');
    }
    return GeoConfig(
      radiusM: (json['radius_m'] as num).toDouble(),
      delta: (json['delta'] as num).toDouble(),
      zonePriority: List.unmodifiable(priority),
      lowered: Map.unmodifiable({
        for (final entry in (json['lowered'] as Map).entries)
          GeoZone.parse(entry.key): Set<String>.unmodifiable(
            (entry.value as List).cast<String>(),
          ),
      }),
      queryInterval: _seconds(json['query_interval_s']),
      queryMoveM: (json['query_move_m'] as num).toDouble(),
      fetchMarginM: (json['fetch_margin_m'] as num).toDouble(),
      maxFixAge: _seconds(json['max_fix_age_s']),
      maxGpsAccuracyM: (json['max_gps_accuracy_m'] as num).toDouble(),
      maxDataAge: _seconds(json['max_data_age_s']),
      strategy: GeoStrategy.parse(json['strategy']),
      zoneConfirmationFrames: zoneFrames,
    );
  }

  static Duration _seconds(Object? value) =>
      Duration(milliseconds: ((value as num) * 1000).round());

  /// Whether [className] is one of the dangerous classes of [zone].
  bool dangerous(String className, GeoZone zone) =>
      lowered[zone]?.contains(className) == true;

  /// delta(c, z) before the decode floor ([GeoStrategy.threshold] only).
  double deltaFor(String className, GeoZone zone) =>
      strategy == GeoStrategy.threshold && dangerous(className, zone)
      ? delta
      : 0;
}

/// Thresholds and geo-context parameters from
/// `assets/config/safety_thresholds.json`, the one file that the app and the
/// evaluation scripts (tool/safety_config.py) both read.
@immutable
class SafetyConfig {
  const SafetyConfig({
    required this.decodeConfidence,
    required this.contextMinConfidence,
    required this.classThresholds,
    required this.serverDefault,
    required this.serverThresholds,
    required this.geo,
    required this.loop,
    this.modelSha256 = '',
    this.speechMinConfidence = 0,
    this.vlmHintMinConfidence = 0.5,
    this.vlmEvidenceWindow = const Duration(milliseconds: 1500),
    this.fallback = false,
  });

  static const assetPath = 'assets/config/safety_thresholds.json';

  /// YoloPostprocessor drops boxes below this before NMS.
  final double decodeConfidence;

  /// Display/crop floor for context classes (road, building, sign, crosswalk)
  /// that never produce warnings.
  final double contextMinConfidence;

  /// App class key ("person", "traffic barrel") -> tau(c), on-device model.
  final Map<String, double> classThresholds;
  final double serverDefault;
  final Map<String, double> serverThresholds;
  final GeoConfig geo;

  /// safety_loop section (constants mirrored for the replay tool).
  final Map<String, dynamic> loop;
  final String modelSha256;

  /// A tracked object is announced only after its confidence has reached this
  /// at least once (safety_loop.speech_min_confidence; 0: no floor).
  final double speechMinConfidence;

  /// A confirmed object goes into a scene-description question only at this
  /// confidence or above (the "vlm" section of the file).
  final double vlmHintMinConfidence;

  /// Detections this long before a frame are evidence for the grounding check.
  final Duration vlmEvidenceWindow;

  /// True when the file could not be read: every warning class uses one
  /// conservative threshold instead of none, so warnings still work.
  final bool fallback;

  factory SafetyConfig.fromJson(Map<String, dynamic> json) {
    if (json['schema'] != 1) {
      throw FormatException('Unsupported safety config ${json['schema']}');
    }
    final decode = ((json['decode'] as Map)['confidence'] as num).toDouble();
    final classes = <String, double>{
      for (final entry in (json['classes'] as Map).entries)
        entry.key as String: (entry.value as num).toDouble(),
    };
    for (final MapEntry(:key, :value) in classes.entries) {
      if (value < decode || value > 1) {
        throw FormatException('Threshold of $key outside [$decode, 1]');
      }
    }
    final server = json['server_model'] as Map;
    final vlm = json['vlm'] as Map? ?? const {};
    return SafetyConfig(
      decodeConfidence: decode,
      contextMinConfidence: (json['context_min_confidence'] as num).toDouble(),
      classThresholds: Map.unmodifiable(classes),
      serverDefault: (server['default'] as num).toDouble(),
      serverThresholds: Map.unmodifiable({
        for (final entry in (server['classes'] as Map).entries)
          entry.key as String: (entry.value as num).toDouble(),
      }),
      geo: GeoConfig.fromJson(Map<String, dynamic>.from(json['geo'] as Map)),
      loop: Map.unmodifiable(json['safety_loop'] as Map),
      modelSha256: json['model_sha256'] as String? ?? '',
      speechMinConfidence:
          ((json['safety_loop'] as Map)['speech_min_confidence'] as num?)
              ?.toDouble() ??
          0,
      vlmHintMinConfidence:
          (vlm['hint_min_confidence'] as num?)?.toDouble() ?? 0.5,
      vlmEvidenceWindow: Duration(
        milliseconds: (vlm['evidence_window_ms'] as num?)?.toInt() ?? 1500,
      ),
    );
  }

  factory SafetyConfig.parse(String text) =>
      SafetyConfig.fromJson(jsonDecode(text) as Map<String, dynamic>);

  /// Used only if the bundled file cannot be read (never expected in a
  /// release build). Warnings keep working with one threshold for all.
  static const fallbackThreshold = 0.30;
  static final SafetyConfig _fallback = SafetyConfig(
    decodeConfidence: 0.10,
    contextMinConfidence: 0.25,
    classThresholds: const {},
    serverDefault: 0.55,
    serverThresholds: const {},
    geo: const GeoConfig(
      radiusM: 30,
      delta: 0,
      zonePriority: GeoZone.values,
      lowered: {},
      queryInterval: Duration(seconds: 5),
      queryMoveM: 10,
      fetchMarginM: 30,
      maxFixAge: Duration(seconds: 10),
      maxGpsAccuracyM: 50,
      maxDataAge: Duration(seconds: 30),
    ),
    loop: const {},
    speechMinConfidence: 0.40,
    fallback: true,
  );

  static SafetyConfig? _current;

  /// The active configuration. The app loads it from the asset bundle at
  /// start ([load]); tests and tools run from the project root read the file.
  static SafetyConfig get current => _current ??= _readLocalFile();
  static set current(SafetyConfig value) => _current = value;

  static Future<SafetyConfig> load(AssetBundle bundle) async {
    try {
      return _current = SafetyConfig.parse(
        await bundle.loadString(assetPath, cache: false),
      );
    } catch (error) {
      debugPrint('SAFETY CONFIG unreadable, uniform fallback: $error');
      return _current = _fallback;
    }
  }

  static SafetyConfig _readLocalFile() {
    try {
      return SafetyConfig.parse(File(assetPath).readAsStringSync());
    } catch (_) {
      return _fallback;
    }
  }

  /// tau(c), or null for a class without a warning rule.
  double? baseThreshold(String className) =>
      classThresholds[className] ?? (fallback ? fallbackThreshold : null);

  /// Warning threshold of [className] in [zone]. [serverModel]: detection
  /// from the LAN server model, which was never swept and keeps its own
  /// floor; geo-context only adjusts the swept on-device thresholds.
  double? threshold(
    String className, {
    bool serverModel = false,
    GeoZone zone = GeoZone.other,
    ThresholdMode mode = ThresholdMode.uniform,
  }) {
    final base = baseThreshold(className);
    if (base == null) return null;
    if (serverModel) {
      return math.max(base, serverThresholds[className] ?? serverDefault);
    }
    if (mode != ThresholdMode.geo || geo.strategy != GeoStrategy.threshold) {
      return base;
    }
    final lowered = base - geo.deltaFor(className, zone);
    // Rounded like tool/safety_config.py, so 0.25 - 0.10 is 0.15, not 0.1499.
    return (math.max(decodeConfidence, lowered) * 10000).round() / 10000;
  }

  /// Whether a track of [className] in [zone] is confirmed early
  /// ([GeoStrategy.confirm]). Never for the LAN server model.
  bool fastConfirm(
    String className, {
    bool serverModel = false,
    GeoZone zone = GeoZone.other,
    ThresholdMode mode = ThresholdMode.uniform,
  }) =>
      !serverModel &&
      mode == ThresholdMode.geo &&
      geo.strategy == GeoStrategy.confirm &&
      geo.dangerous(className, zone);
}
