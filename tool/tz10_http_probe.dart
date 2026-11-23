// dart run tool/tz10_http_probe.dart -- existing local FastAPI/Ollama required.
import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:http/http.dart' as http;
import 'package:yolo_live_detection/services/vlm_service.dart';

Future<void> main() async {
  final manifest = jsonDecode(
    await File('docs/qwen3_vl_quality_manifest.json').readAsString(),
  ) as List;
  final jpeg = await File((manifest.first as Map)['path'] as String)
      .readAsBytes();
  final backend = HttpVlmBackend(Uri.parse('http://127.0.0.1:8000'));
  final frame = VlmFrame(jpeg, DateTime.now().toUtc());
  final result = await backend.describe(
    frame,
    'tz10-http-${DateTime.now().microsecondsSinceEpoch}',
    Completer<void>().future,
  );
  final abort = Completer<void>();
  final id = 'tz10-abort-${DateTime.now().microsecondsSinceEpoch}';
  final timer = Timer(const Duration(milliseconds: 50), abort.complete);
  try {
    await backend.describe(frame, id, abort.future);
    result['abort_honored'] = false;
  } on http.RequestAbortedException {
    result['abort_honored'] = true;
  } finally {
    timer.cancel();
    await backend.cancel(id);
    backend.dispose();
  }
  await File('docs/tz10_http_transport.json')
      .writeAsString(const JsonEncoder.withIndent('  ').convert(result));
  stdout.writeln(jsonEncode(result['client_transport']));
  if (result['abort_honored'] != true) throw StateError('HTTP abort failed');
}
