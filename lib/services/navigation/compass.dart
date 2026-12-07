import 'dart:async';

import 'package:flutter/services.dart';

import 'geo.dart';

/// Magnetic declination at [where], degrees east of true north (Android
/// GeomagneticField, CompassBridge.kt); null when unavailable. A compass
/// heading plus the declination is a true heading, as bearings between
/// coordinates are.
Future<double?> magneticDeclination(LatLng where) async {
  try {
    return await const MethodChannel(
      'navisense/compass',
    ).invokeMethod<double>('declination', {'lat': where.lat, 'lon': where.lon});
  } on MissingPluginException {
    return null;
  } on PlatformException {
    return null;
  }
}

/// Direction the user faces, for "впереди слева" while standing still.
abstract interface class CompassSource {
  /// Starts the sensor (idempotent).
  void start();
  void stop();

  /// Latest fresh, reliable heading in degrees (magnetic north), or null.
  double? get heading;
}

/// Orientation of the back camera, for ground-plane distance estimates.
class CameraTilt {
  const CameraTilt({required this.pitch, required this.roll});

  /// Elevation of the camera axis, degrees; negative when looking down.
  final double pitch;

  /// Sideways tilt of the upright phone, degrees.
  final double roll;
}

/// Same sensor as [CompassSource], shared by several features: it runs while
/// at least one owner holds it.
abstract interface class TiltSource {
  void hold(Object owner);
  void release(Object owner);
  CameraTilt? get tilt;
}

/// Android rotation-vector sensor (CompassBridge.kt). It runs only while held
/// to save battery. [start]/[stop] are the navigation's own hold.
class NativeCompass implements CompassSource, TiltSource {
  NativeCompass({DateTime Function()? clock, this.listen})
    : _clock = clock ?? DateTime.now;

  static const _events = EventChannel('navisense/compass/events');
  static const _maxAge = Duration(seconds: 2);

  /// SensorManager.SENSOR_STATUS_UNRELIABLE.
  static const _unreliable = 0;

  final DateTime Function() _clock;

  /// Visible for tests: replaces the platform stream subscription.
  final StreamSubscription<dynamic>? Function(void Function(dynamic))? listen;
  final Object _navigationOwner = Object();
  final Set<Object> _owners = {};
  StreamSubscription<dynamic>? _subscription;
  double? _heading;
  DateTime? _headingAt;
  CameraTilt? _tilt;
  DateTime? _tiltAt;

  @override
  void start() => hold(_navigationOwner);

  @override
  void stop() => release(_navigationOwner);

  @override
  void hold(Object owner) {
    final alreadyRunning = _owners.isNotEmpty;
    _owners.add(owner);
    if (alreadyRunning) return;
    _subscription = listen != null
        ? listen!(onEvent)
        : _events.receiveBroadcastStream().listen(
            onEvent,
            onError: (Object _) {
              _heading = null;
              _tilt = null;
            },
          );
  }

  @override
  void release(Object owner) {
    _owners.remove(owner);
    if (_owners.isNotEmpty) return;
    unawaited(_subscription?.cancel());
    _subscription = null;
    _heading = null;
    _tilt = null;
  }

  /// Visible for tests.
  void onEvent(dynamic event) {
    if (event is! Map) return;
    final now = _clock();
    final pitch = event['pitch'], roll = event['roll'];
    if (pitch is num && roll is num && pitch.isFinite && roll.isFinite) {
      _tilt = CameraTilt(pitch: pitch.toDouble(), roll: roll.toDouble());
      _tiltAt = now;
    }
    final heading = event['heading'], accuracy = event['accuracy'];
    if (heading is! num || accuracy == _unreliable) {
      _heading = null;
      return;
    }
    _heading = heading.toDouble() % 360;
    _headingAt = now;
  }

  bool _fresh(DateTime? at) => at != null && _clock().difference(at) <= _maxAge;

  @override
  double? get heading => _fresh(_headingAt) ? _heading : null;

  /// Tilt does not depend on the magnetometer, so it ignores compass accuracy.
  @override
  CameraTilt? get tilt => _fresh(_tiltAt) ? _tilt : null;
}
