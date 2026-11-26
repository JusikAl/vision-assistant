import 'package:flutter_dotenv/flutter_dotenv.dart';

class AppConfig {
  AppConfig._();

  static Future<void>? _loadFuture;
  static Uri? lanServer;

  // Загрузка конфигурации из .env
  static Future<void> load() {
    return _loadFuture ??= dotenv.load(fileName: '.env');
  }

  // IP сервера
  static String get serverHost {
    return lanServer?.host ?? '';
  }

  // Порт сервера
  static int get serverPort {
    return lanServer?.port ?? 8000;
  }

  // HTTP
  static String get httpBaseUrl {
    return 'http://$serverHost:$serverPort';
  }

  // WebSocket
  static String get wsBaseUrl {
    return 'ws://$serverHost:$serverPort';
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
