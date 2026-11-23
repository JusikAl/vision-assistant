// Real camera baseline/OWW comparison. Additional speech samples use synthetic
// detections, clearly separated from real YOLO observations. No photos/audio saved.
// flutter run --profile --no-resident -d <device> -t tool/tz10_android_smoke.dart
import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter_localizations/flutter_localizations.dart';
import 'package:yolo_live_detection/app_config.dart';
import 'package:yolo_live_detection/live_camera_page.dart';
import 'package:yolo_live_detection/safety_tts_service.dart';
import 'package:yolo_live_detection/services/vlm_service.dart';

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  await AppConfig.load();
  final key = GlobalKey();
  runApp(
    MaterialApp(
      locale: const Locale('ru'),
      supportedLocales: const [Locale('ru')],
      localizationsDelegates: GlobalMaterialLocalizations.delegates,
      home: LiveCameraPage(key: key),
    ),
  );
  unawaited(run(key));
}

Future<void> until(bool Function() ready, {int seconds = 45}) async {
  final watch = Stopwatch()..start();
  while (!ready()) {
    if (watch.elapsed.inSeconds > seconds) {
      throw TimeoutException('Android smoke stage');
    }
    await Future<void>.delayed(const Duration(milliseconds: 20));
  }
}

Map<String, dynamic> stats(List<double> samples) {
  if (samples.isEmpty) return {'n': 0};
  final sorted = samples.toList()..sort();
  return {
    'n': sorted.length,
    'p50': sorted[sorted.length ~/ 2],
    'p95': sorted[((sorted.length - 1) * .95).ceil()],
  };
}

Future<void> run(GlobalKey key) async {
  final report = <String, dynamic>{
    'synthetic_speech_evidence': true,
    'camera_metrics_source':
        'real NV21 camera -> local YOLO result, Dart callback anchors',
    'tts_onset': 'native start callback; not acoustic ground truth',
  };
  const root = '/storage/emulated/0/Android/data/com.example.camera/files/tz10';
  try {
    await until(() => key.currentState != null);
    final dynamic page = key.currentState;
    await until(() => page.controller?.value.isInitialized == true);
    await until(() => page.diagnosticWake.isListening == true);
    final SafetyTtsService speech = page.diagnosticSpeech;
    for (final wake in [false, true]) {
      await page.setWakeListeningForDiagnostics(wake);
      if (wake) await until(() => page.diagnosticWake.isListening == true);
      await page.startDetection();
      await until(() => page.lastResult != null);
      final camera = <double>[], inference = <double>[];
      DateTime? previous;
      final window = Stopwatch()..start();
      while (window.elapsed.inSeconds < 20) {
        final DateTime? result = page.lastResult;
        if (result != null && result != previous) {
          previous = result;
          camera.add(page.cameraToResultMs as double);
          inference.add(page.yoloMs as double);
        }
        await Future<void>.delayed(const Duration(milliseconds: 10));
      }
      final cameraWindowMs = window.elapsedMilliseconds;
      final samples = <String, List<double>>{};
      speech.onLatencyMeasured = (metrics) {
        for (final e in metrics.entries) {
          samples.putIfAbsent(e.key, () => []).add(e.value);
        }
      };
      await page.stopDetection();
      // Clearly synthetic detections; exercise real confirmation, queue and engine.
      for (var i = 0; i < 8; i++) {
        speech.resetScene();
        final evidence = [
          {
            'class_name': 'Stairs',
            'confidence': .95,
            'bbox': [200.0, 100.0, 400.0, 400.0],
          },
        ];
        final before = samples['camera_to_tts_ms']?.length ?? 0;
        speech.onDetections(
          detections: evidence,
          imageWidth: 640,
          imageHeight: 480,
          frameAgeMs: camera.isEmpty ? 0 : camera.last,
        );
        await Future<void>.delayed(const Duration(milliseconds: 150));
        speech.onDetections(
          detections: evidence,
          imageWidth: 640,
          imageHeight: 480,
          frameAgeMs: camera.isEmpty ? 0 : camera.last,
        );
        await until(
          () => (samples['camera_to_tts_ms']?.length ?? 0) > before,
          seconds: 8,
        );
        await speech.stop();
        await Future<void>.delayed(const Duration(milliseconds: 150));
      }
      final phase = {
        'oww_enabled': wake,
        'real_camera_to_yolo_ms': stats(camera),
        'yolo_inference_ms': stats(inference),
        'frames': camera.length,
        'window_ms': cameraWindowMs,
        'synthetic_safety_ms': {
          for (final e in samples.entries) e.key: stats(e.value),
        },
      };
      report[wake ? 'oww' : 'baseline'] = phase;
      debugPrint('TZ10 PHASE ${jsonEncode(phase)}');
    }
    await page.startDetection();
    await until(() => page.lastResult != null);
    final before = page.lastResult;
    final pending = page.describeEnvironment();
    final duringVlm = <String, List<double>>{};
    final vlmWindows = <String, List<DateTime>>{};
    var finished = false;
    unawaited(
      pending.then<void>((_) {
        finished = true;
      }),
    );
    // Duplicate request must be rejected while the original owns the capture slot.
    await Future<void>.delayed(const Duration(milliseconds: 20));
    final duplicate = await page.describeEnvironment();
    DateTime? lastFrame;
    while (!finished) {
      final DateTime? frame = page.lastResult;
      final stage = (page.diagnosticVlm as VlmService).state.name;
      if (frame != null && frame != lastFrame) {
        lastFrame = frame;
        duringVlm.putIfAbsent(stage, () => []).add(page.yoloMs as double);
        vlmWindows.putIfAbsent(stage, () => []).add(frame);
      }
      await Future<void>.delayed(const Duration(milliseconds: 20));
    }
    await pending;
    report['vlm'] = {
      'state': (page.diagnosticVlm as VlmService).state.name,
      'duplicate_rejected': duplicate == null,
      'camera_continued': page.running == true && page.lastResult != before,
      'camera_during_vlm': {
        for (final entry in duringVlm.entries)
          entry.key: {
            ...stats(entry.value),
            if (vlmWindows[entry.key]!.length > 1)
              'fps':
                  (vlmWindows[entry.key]!.length - 1) *
                  1000000 /
                  vlmWindows[entry.key]!.last
                      .difference(vlmWindows[entry.key]!.first)
                      .inMicroseconds,
          },
      },
      'measurement': page.diagnosticVlm.lastMeasurement,
    };
    await until(() => page.diagnosticWake.isListening == true, seconds: 15);
    report['wake_listening_at_end'] = page.diagnosticWake.isListening;
    report['passed'] = true;
    debugPrint('TZ10 SMOKE COMPLETE');
  } catch (error, stack) {
    report['passed'] = false;
    report['error'] = error.toString();
    debugPrint('TZ10 SMOKE ERROR $error\n$stack');
  } finally {
    final file = File('$root/android-smoke.json');
    await file.parent.create(recursive: true);
    await file.writeAsString(
      const JsonEncoder.withIndent('  ').convert(report),
    );
  }
}
