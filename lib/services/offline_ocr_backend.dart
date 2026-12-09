import 'package:flutter/services.dart';

import 'vlm_service.dart';

class OcrLine {
  const OcrLine(this.text, this.score, this.top, this.height);
  final String text;
  final double score, top, height;
}

/// Last resort for «прочитай» / «какой автобус» with neither internet nor the
/// PC server: PaddleOCR PP-OCRv5 (cyrillic, incl. Kazakh) on the phone, see
/// OcrEngine.kt. It reads text verbatim and cannot describe a scene.
class OfflineOcrBackend implements VlmBackend {
  OfflineOcrBackend({Future<Map<dynamic, dynamic>?> Function(Uint8List)? read})
    : _read = read ?? _platformRead;

  static const _channel = MethodChannel('navisense/ocr');
  static Future<Map<dynamic, dynamic>?> _platformRead(Uint8List jpeg) =>
      _channel.invokeMapMethod<dynamic, dynamic>('read', {'jpeg': jpeg});

  final Future<Map<dynamic, dynamic>?> Function(Uint8List) _read;

  static bool supports(VlmTask task) => task != VlmTask.describe;

  @override
  Future<Map<String, dynamic>> describe(
    VlmFrame frame,
    String requestId,
    Future<void> abort, {
    VlmSentenceSink? onSentence,
  }) async {
    if (!supports(frame.task)) {
      throw UnsupportedError('Offline OCR cannot describe a scene');
    }
    final reply = await _read(frame.jpeg);
    final lines = [
      for (final raw in (reply?['lines'] as List?) ?? const [])
        if (raw is Map && raw['text'] is String)
          OcrLine(
            (raw['text'] as String).trim(),
            (raw['score'] as num?)?.toDouble() ?? 0,
            (raw['top'] as num?)?.toDouble() ?? 0,
            ((raw['bottom'] as num?)?.toDouble() ?? 0) -
                ((raw['top'] as num?)?.toDouble() ?? 0),
          ),
    ].where((line) => line.text.isNotEmpty).toList();
    return {
      'request_id': requestId,
      'status': 'success',
      'captured_at': frame.capturedAt.toUtc().toIso8601String(),
      'description': frame.task == VlmTask.bus
          ? spokenBus(lines)
          : spokenText(lines),
      'provider': 'offline_ocr',
      'ocr_ms': reply?['ms'],
      'ocr_lines': lines.length,
    };
  }

  /// «Без интернета прочитано: «Аптека 24». «Дәріхана».»
  static String spokenText(List<OcrLine> lines) {
    if (lines.isEmpty) return 'Текста не видно.';
    final parts = <String>[];
    var length = 0;
    for (final line in lines) {
      final part = '«${line.text}»';
      if (length + part.length > 480) break;
      parts.add(part);
      length += part.length + 2;
    }
    return 'Без интернета прочитано: ${parts.join('. ')}.';
  }

  /// Largest short token with digits, e.g. "32", "12А", "141".
  static String spokenBus(List<OcrLine> lines) {
    final route = RegExp(r'^\d{1,3}[а-яА-Яa-zA-Z]?$');
    final candidates = <OcrLine>[
      for (final line in lines)
        for (final token in line.text.split(RegExp(r'\s+')))
          if (route.hasMatch(token))
            OcrLine(token, line.score, line.top, line.height),
    ]..sort((a, b) => b.height.compareTo(a.height));
    if (candidates.isEmpty) return 'Номер автобуса не виден.';
    return 'Похоже, автобус номер ${candidates.first.text}. '
        'Прочитано без интернета, проверьте.';
  }

  @override
  Future<void> cancel(String requestId) async {}

  @override
  void dispose() {}
}
