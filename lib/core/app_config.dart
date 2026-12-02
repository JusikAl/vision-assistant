class AppConfig {
  AppConfig._();

  /// Адрес выбранного LAN-сервера (задаётся LanConnectionService).
  static Uri? lanServer;

  // IP сервера
  static String get serverHost {
    return lanServer?.host ?? '';
  }

  // Порт сервера
  static int get serverPort {
    return lanServer?.port ?? 8000;
  }

  // HTTP
  /// `https` when the server announced a pinned TLS certificate.
  static bool get tls => lanServer?.scheme == 'https';

  static String get httpBaseUrl {
    return '${tls ? 'https' : 'http'}://$serverHost:$serverPort';
  }

  // WebSocket
  static String get wsBaseUrl {
    return '${tls ? 'wss' : 'ws'}://$serverHost:$serverPort';
  }

  // YOLO + Depth
  static String get wsDetectUrl {
    return '$wsBaseUrl/ws/detect';
  }

  // HTTP detection
  static String get detectUrl {
    return '$httpBaseUrl/detect';
  }

  // Server health
  static String get healthUrl {
    return '$httpBaseUrl/health';
  }

  // VLM is independent of the detection mode and its WebSocket connection.
  static Uri get vlmBaseUrl {
    return lanServer ?? (throw StateError('LAN server has not been selected'));
  }
}
