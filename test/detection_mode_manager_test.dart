import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:navisense/services/detection_mode_manager.dart';

void main() {
  test('plain ws is refused: frames never leave without pinned TLS', () async {
    final server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
    var requests = 0;
    final listening = server.listen((request) async {
      requests++;
      await (await WebSocketTransformer.upgrade(request)).close();
    });
    try {
      final manager = DetectionModeManager();
      final channel = await manager.tryConnect('ws://127.0.0.1:${server.port}');
      expect(channel, isNull);
      expect(manager.lastConnectionError, contains('wss'));
      expect(requests, 0);
    } finally {
      await listening.cancel();
      await server.close(force: true);
    }
  });

  test('mode transitions keep online/offline negotiation', () {
    final manager = DetectionModeManager();
    manager.setConnected();
    expect(manager.isConnected, isTrue);
    manager.setOffline();
    expect(manager.isOffline, isTrue);
    manager.setUnavailable();
    expect(manager.isConnected, isFalse);
    expect(manager.isOffline, isFalse);
  });

  test('a server without the pinned certificate is not trusted', () async {
    final server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
    final requests = server.listen((request) {
      request.response.statusCode = HttpStatus.serviceUnavailable;
      request.response.close();
    });
    try {
      final manager = DetectionModeManager();
      final channel = await manager.tryConnect(
        'wss://127.0.0.1:${server.port}',
      );
      expect(channel, isNull);
      expect(manager.isConnected, isFalse);
      expect(manager.lastConnectionError, isNotEmpty);
    } finally {
      await requests.cancel();
      await server.close(force: true);
    }
  });
}
