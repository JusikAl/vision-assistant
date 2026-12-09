// On-device half of the 20-image parity check (block 5): the production
// LocalYoloService runs the NV21 frames prepared by
// `python tool/parity_images.py prepare` and writes phone.json for
// `python tool/parity_images.py compare`.
//
//   adb push build/parity /sdcard/Android/data/kz.navisense.app/files/geo-experiment/
//   flutter run --profile -d <device> -t tool/device_parity.dart
//   adb pull /sdcard/Android/data/kz.navisense.app/files/geo-experiment/parity/phone.json build/parity/
//
// Frames are read from app-specific storage only; no camera, network or
// microphone. Rotation 0, as on the PC bridge (tool/tz13_yolo_bridge.dart).
import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:camera/camera.dart';
import 'package:crypto/crypto.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:navisense/services/geo_context/geo_experiment_log.dart';
import 'package:navisense/services/local_yolo_service.dart';

final _status = ValueNotifier<String>('Parity: starting…');

void main() {
  WidgetsFlutterBinding.ensureInitialized();
  runApp(
    MaterialApp(
      home: Scaffold(
        body: Center(
          child: ValueListenableBuilder<String>(
            valueListenable: _status,
            builder: (_, text, _) => Padding(
              padding: const EdgeInsets.all(24),
              child: Text(text, textAlign: TextAlign.center),
            ),
          ),
        ),
      ),
    ),
  );
  WidgetsBinding.instance.addPostFrameCallback((_) => unawaited(_run()));
}

void _say(String text) {
  _status.value = text;
  debugPrint('PARITY $text');
}

Future<void> _run() async {
  final service = LocalYoloService();
  try {
    final dir = Directory(
      '${(await GeoExperimentLog.directory()).path}/parity',
    );
    final manifestFile = File('${dir.path}/manifest.json');
    if (!manifestFile.existsSync()) {
      _say('No ${manifestFile.path}. Push build/parity first (see header).');
      return;
    }
    final manifest =
        jsonDecode(await manifestFile.readAsString()) as Map<String, dynamic>;
    final model = await rootBundle.load(LocalYoloService.modelAssetPath);
    final modelSha = sha256
        .convert(
          model.buffer.asUint8List(model.offsetInBytes, model.lengthInBytes),
        )
        .toString();
    if (manifest['model_sha256'] != null &&
        manifest['model_sha256'] != modelSha) {
      _say('WARNING model differs from the PC one: $modelSha');
    }
    const meta = MethodChannel('navigation/beta');
    Map<Object?, Object?> device = const {};
    try {
      device =
          await meta.invokeMethod<Map<Object?, Object?>>('metadata') ??
          const {};
    } catch (_) {}

    await service.initialize();
    service.beginSession();
    final images = <Map<String, Object?>>[];
    final yoloMs = <double>[];
    final items = (manifest['images'] as List).cast<Map<String, dynamic>>();
    for (final (index, item) in items.indexed) {
      final width = item['width'] as int;
      final height = item['height'] as int;
      final stride = item['stride'] as int;
      final bytes = await File('${dir.path}/${item['file']}').readAsBytes();
      // ignore: deprecated_member_use
      final frame = CameraImage.fromPlatformData({
        'format': 17,
        'width': width,
        'height': height,
        'planes': [
          {'bytes': bytes, 'bytesPerRow': stride},
        ],
      });
      final result = await service.detectNv21(frame, 0);
      if (result.imageWidth != width || result.imageHeight != height) {
        throw StateError(
          '${item['name']}: got ${result.imageWidth}x${result.imageHeight}',
        );
      }
      if (!result.isFirstFrame) yoloMs.add(result.yoloMs);
      images.add({
        'name': item['name'],
        'detections': [
          for (final d in result.detections)
            {
              'class_name': d['class_name'],
              'confidence': d['confidence'],
              'bbox': d['bbox'],
            },
        ],
      });
      _say(
        '${index + 1}/${items.length} ${item['name']}: '
        '${result.detections.length} boxes, ${result.yoloMs.toStringAsFixed(1)} ms',
      );
    }
    yoloMs.sort();
    final out = File('${dir.path}/phone.json');
    await out.writeAsString(
      const JsonEncoder.withIndent(' ').convert({
        'device': device['model'],
        'android_sdk': device['android_sdk'],
        'app_version': device['version_name'],
        'xnnpack': service.xnnpackActive,
        'threads': service.threads,
        'model_sha256': modelSha,
        'median_yolo_ms': yoloMs.isEmpty ? null : yoloMs[yoloMs.length ~/ 2],
        'images': images,
      }),
    );
    _say(
      'DONE ${images.length} images, xnnpack=${service.xnnpackActive} '
      'threads=${service.threads}\n${out.path}',
    );
  } catch (error, stack) {
    _say('ERROR $error');
    debugPrint('$stack');
  } finally {
    await service.dispose();
  }
}
