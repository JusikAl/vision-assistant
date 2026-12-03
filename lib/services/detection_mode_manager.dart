import 'package:web_socket_channel/io.dart';
import 'package:web_socket_channel/web_socket_channel.dart';

import 'tls_pinning.dart';

enum DetectionMode { unavailable, offline, connected }

/// Only negotiates availability/state. Camera and detection results stay
/// in LiveCameraPage, so the existing server protocol is unchanged.
class DetectionModeManager {
  DetectionMode mode = DetectionMode.unavailable;
  String? lastConnectionError;

  bool get isOffline => mode == DetectionMode.offline;
  bool get isConnected => mode == DetectionMode.connected;

  Future<WebSocketChannel?> tryConnect(String url) async {
    WebSocketChannel? channel;
    try {
      final uri = Uri.parse(url);
      if (uri.scheme != 'wss') {
        throw ArgumentError.value(url, 'url', 'LAN detection needs wss');
      }
      // Same certificate pin and pairing token as health checks and VLM.
      channel = IOWebSocketChannel.connect(
        uri,
        headers: TlsPins.instance.headersFor(uri),
        customClient: TlsPins.instance.httpClient(),
      );
      await channel.ready.timeout(const Duration(seconds: 3));
      lastConnectionError = null;
      return channel;
    } catch (error) {
      lastConnectionError = error.toString();
      try {
        await channel?.sink.close().timeout(const Duration(milliseconds: 600));
      } catch (_) {}
      return null;
    }
  }

  void setConnected() => mode = DetectionMode.connected;
  void setOffline() => mode = DetectionMode.offline;
  void setUnavailable() => mode = DetectionMode.unavailable;
}
