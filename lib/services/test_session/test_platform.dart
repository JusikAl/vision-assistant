import 'dart:io';

import 'package:flutter/services.dart';

/// Android side of the test mode (TestSessionBridge.kt).
class TestPlatform {
  const TestPlatform();
  static const _channel = MethodChannel('navisense/test_session');

  Future<bool> readEnabled() async =>
      await _channel.invokeMethod<bool>('readEnabled') ?? false;

  Future<void> writeEnabled(bool value) =>
      _channel.invokeMethod<void>('writeEnabled', value);

  /// App-specific external storage, `test-sessions/`.
  Future<Directory> directory() async {
    final path = await _channel.invokeMethod<String>('directory');
    if (path == null || path.isEmpty) throw StateError('no test directory');
    return Directory(path);
  }

  /// App version and phone model for session.json.
  Future<Map<String, Object?>> metadata() async {
    final data = await _channel.invokeMapMethod<String, Object?>('metadata');
    return data ?? const {};
  }

  /// Rotates and compresses one NV21 camera frame on a background thread.
  Future<void> saveFrame({
    required String path,
    required Uint8List nv21,
    required int width,
    required int height,
    required int stride,
    required int rotation,
    required int quality,
  }) => _channel.invokeMethod<void>('saveFrame', {
    'path': path,
    'nv21': nv21,
    'width': width,
    'height': height,
    'stride': stride,
    'rotation': rotation,
    'quality': quality,
  });

  /// Writes what the app shows now (camera, boxes, zone, phrase) as PNG.
  Future<void> screenshot(String path) =>
      _channel.invokeMethod<void>('screenshot', {'path': path});

  /// Zips the session folder and opens the system Share sheet.
  Future<void> share(String directory) =>
      _channel.invokeMethod<void>('share', {'directory': directory});
}
