import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';

/// How fast the app speaks. [rate] is in flutter_tts units: 0.5 is the
/// voice's own normal speed on Android.
enum SpeechSpeed {
  slow(0.40, 'Медленная'),
  normal(0.50, 'Обычная'),
  fast(0.65, 'Быстрая'),
  fastest(0.80, 'Очень быстрая');

  const SpeechSpeed(this.rate, this.label);
  final double rate;
  final String label;
}

/// User choices kept between launches.
///
/// The voice warnings switch is not here on purpose: warnings switched off
/// once, perhaps by a stray tap, must not stay off in the next walk.
@immutable
class AppSettings {
  const AppSettings({
    this.briefWarnings = true,
    this.haptics = true,
    this.offlineOnly = false,
    this.speechSpeed = SpeechSpeed.normal,
  });

  /// A missing or damaged value becomes its default.
  factory AppSettings.fromMap(Map<String, Object?> map) {
    const defaults = AppSettings();
    bool flag(String key, bool fallback) =>
        map[key] is bool ? map[key]! as bool : fallback;
    return AppSettings(
      briefWarnings: flag('brief_warnings', defaults.briefWarnings),
      haptics: flag('haptics', defaults.haptics),
      offlineOnly: flag('offline_only', defaults.offlineOnly),
      speechSpeed:
          SpeechSpeed.values.asNameMap()[map['speech_speed']] ??
          defaults.speechSpeed,
    );
  }

  final bool briefWarnings, haptics, offlineOnly;
  final SpeechSpeed speechSpeed;

  Map<String, Object> toMap() => {
    'brief_warnings': briefWarnings,
    'haptics': haptics,
    'offline_only': offlineOnly,
    'speech_speed': speechSpeed.name,
  };

  AppSettings copyWith({
    bool? briefWarnings,
    bool? haptics,
    bool? offlineOnly,
    SpeechSpeed? speechSpeed,
  }) => AppSettings(
    briefWarnings: briefWarnings ?? this.briefWarnings,
    haptics: haptics ?? this.haptics,
    offlineOnly: offlineOnly ?? this.offlineOnly,
    speechSpeed: speechSpeed ?? this.speechSpeed,
  );
}

/// Android side: SettingsBridge.kt (app-private preferences).
class AppSettingsStore {
  const AppSettingsStore();
  static const _channel = MethodChannel('navisense/settings');

  Future<AppSettings> read() async => AppSettings.fromMap(
    await _channel.invokeMapMethod<String, Object?>('read') ?? const {},
  );

  Future<void> write(AppSettings settings) =>
      _channel.invokeMethod<void>('write', settings.toMap());
}
