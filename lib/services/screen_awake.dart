import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';

/// Keeps the screen on while detection or route guidance runs.
///
/// A screen timeout pauses the app: speech is disabled in the background, so
/// a blind user would silently lose obstacle warnings and route instructions.
/// Android's FLAG_KEEP_SCREEN_ON (MainActivity.kt) holds only while this
/// activity is visible and needs no wake-lock permission.
class ScreenAwake {
  ScreenAwake({@visibleForTesting Future<void> Function(bool on)? apply})
    : _apply = apply ?? _platform;

  static const _channel = MethodChannel('navisense/screen');

  static Future<void> _platform(bool on) async {
    try {
      await _channel.invokeMethod<void>('keepOn', on);
    } on MissingPluginException {
      // Hosts without the Android activity (tests, other platforms).
    } on PlatformException catch (error) {
      debugPrint('Screen keep-on failed: $error');
    }
  }

  final Future<void> Function(bool on) _apply;
  bool _on = false;

  bool get isOn => _on;

  /// Sends only changes, so it is cheap to call on every state update.
  void set(bool on) {
    if (on == _on) return;
    _on = on;
    unawaited(_apply(on));
  }
}
