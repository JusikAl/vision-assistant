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

  // The LAN server always uses pinned TLS (see TlsPins).
  static String get httpBaseUrl {
    return 'https://$serverHost:$serverPort';
  }

  // WebSocket
  static String get wsBaseUrl {
    return 'wss://$serverHost:$serverPort';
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
