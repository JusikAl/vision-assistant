import 'dart:async';

import 'package:camera/camera.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart' show rootBundle;

import 'diagnostic_log.dart';
import 'local_yolo_service.dart';
import 'yolo_engine_race.dart';
import 'yolo_engine_record.dart';

/// The detector on the CPU, plus a second engine on the phone's GPU when that
/// one is proven to work and to be faster there.
///
/// The detector shares the CPU cores with the camera, the wake word and the
/// speech models, and every layer of the network waits for its slowest thread:
/// alone it needs 60-70 ms, inside the app 160-200 ms. The GPU has nothing of
/// that to share.
///
/// The CPU engine starts first and stays loaded, so detection never waits for
/// the GPU and always has something to fall back to:
///  1. [prepareGpu] opens the GPU engine after the rest of the app is ready.
///     A driver that crashes the app is remembered and not touched again
///     ([GpuRecord]); one that computes the check pictures wrong is refused
///     (yolo_self_check.dart).
///  2. During detection [EngineRace] compares both on real frames.
///  3. After a GPU error or a frame without an answer the CPU goes on at
///     once, and the GPU is not used until the next launch.
class AdaptiveYoloService extends LocalYoloService {
  AdaptiveYoloService({
    super.modelLoader,
    super.workerEntryPoint,
    GpuRecordStore? store,
    EngineRace? race,
    this.maxRetryAge = const Duration(milliseconds: 500),
    @visibleForTesting this.gpuEngine = _openGpu,
  }) : _store = store ?? GpuRecordStore(),
       race = race ?? EngineRace();

  /// The same network as the CPU's INT8 model, not quantized: GPUs compute in
  /// floating point. Its warnings match (results/gpu_engine/README.md).
  static const gpuModelAsset = 'assets/models/yolo11n_rod_float.tflite';
  static const gpuCheckAsset = 'assets/models/yolo11n_rod_float_check.bin';

  /// Fastest first. 16-bit arithmetic is about twice as much work per second
  /// on a phone GPU, but some drivers compute it wrong; 32-bit then remains.
  static const gpuModes = ['fp16', 'fp32'];

  /// A GPU engine this many times slower than the CPU is unloaded.
  static const hopeless = 1.5;

  /// After a quick GPU error the CPU still analyses the same frame. A frame
  /// older than this is let go: the next live one is worth more.
  final Duration maxRetryAge;

  /// Far beyond any useful frame time: the driver is stuck.
  static const gpuHungThreshold = Duration(seconds: 4);

  static LocalYoloService _openGpu(String mode) => LocalYoloService(
    gpu: mode,
    // Its thread only waits for the GPU; the fast cores are for the others.
    pinPerformanceCores: false,
    modelAsset: gpuModelAsset,
    expectedCheck: () => rootBundle.load(gpuCheckAsset),
    slowFrameThreshold: const Duration(seconds: 2),
    hungFrameThreshold: gpuHungThreshold,
  );

  final LocalYoloService Function(String mode) gpuEngine;
  final GpuRecordStore _store;
  final EngineRace race;

  LocalYoloService? _gpu;
  String _gpuMode = '';
  GpuRecord? _record;
  Future<void>? _preparing;
  bool _gaveUp = false, _closed = false;

  /// Told about every change of the engine, for the session log.
  void Function(String event, Map<String, Object?> data)? onEngine;

  /// What the diagnostics page shows about the two engines.
  String get summary {
    String ms(double? value) =>
        value == null ? 'не измерен' : '${value.round()} мс';
    final verdict = _record?.verdicts.values;
    final gpu = _gpu != null
        ? 'видеоядро ($_gpuMode) ${ms(race.gpuMs)}'
        : _preparing != null
        ? 'видеоядро проверяется'
        : verdict == null || verdict.isEmpty
        ? 'видеоядро не проверялось'
        : 'видеоядро не используется (${verdict.map((v) => v.text).toSet().join(', ')})';
    final active = race.active == YoloEngine.gpu ? 'видеоядро' : 'процессор';
    return 'работает $active; процессор ${ms(race.cpuMs)}, $gpu';
  }

  /// Opens the GPU engine in the background. Call it when the other models
  /// are loaded, and again whenever detection stops.
  ///
  /// [idle]: detection is off. The very first opening on a phone happens only
  /// then, because a bad driver could take the whole app down with it.
  Future<void> prepareGpu({required bool idle}) =>
      _preparing ??= _prepareGpu(idle).whenComplete(() => _preparing = null);

  Future<void> _prepareGpu(bool idle) async {
    if (_closed || _gaveUp || _gpu != null || !isReady) return;
    final record = _record ??= await _readRecord();
    if (record == null || _closed) return;

    for (final mode in gpuModes) {
      final known = record.verdicts[mode];
      if (known == GpuVerdict.slow || known == GpuVerdict.failed) return;
      if (known != null && !known.usable) continue;
      if (known == null && !idle) return;

      record
        ..opening = mode
        ..usedAt = DateTime.now().millisecondsSinceEpoch;
      if (!_store.write(record)) return;
      final engine = gpuEngine(mode);
      GpuVerdict verdict;
      try {
        await engine.initialize();
        verdict = GpuVerdict.works;
      } on YoloSelfCheckFailed catch (error) {
        verdict = GpuVerdict.wrong;
        debugPrint('YOLO GPU $mode refused: $error');
      } catch (error) {
        verdict = GpuVerdict.unavailable;
        debugPrint('YOLO GPU $mode unavailable: $error');
      }
      record
        ..opening = null
        ..unfinished = 0
        ..verdicts[mode] = verdict;
      _store.write(record);
      onEngine?.call('gpu_opened', {
        'precision': mode,
        'verdict': verdict.name,
        'init_ms': engine.interpreterInitMs.round(),
        'check_ms': engine.warmupInferenceMs.round(),
      });
      if (verdict != GpuVerdict.works || _closed) {
        unawaited(engine.dispose());
        if (_closed) return;
        continue;
      }
      _gpu = engine;
      _gpuMode = mode;
      race.gpuReady(cpuMs: record.cpuMs, gpuMs: record.gpuMs);
      return;
    }
  }

  Future<GpuRecord?> _readRecord() async {
    final record = await _store.read();
    if (record == null) return null;
    final since = record.usedAt;
    final opening = record.opening;
    if (opening != null) {
      // The app ended while the driver was opening: a crash, or the user
      // closed it at that moment. Only the crash is certain.
      record
        ..opening = null
        ..unfinished += 1;
      if (record.unfinished >= 3 ||
          await _store.crashedSince(since ?? 0, inGpuLibrary: false)) {
        record.verdicts[opening] = GpuVerdict.crashed;
      }
      _store.write(record);
    } else if (since != null &&
        await _store.crashedSince(since, inGpuLibrary: true)) {
      // It opened well and crashed later.
      for (final mode in gpuModes) {
        if (record.verdicts[mode] == GpuVerdict.works) {
          record.verdicts[mode] = GpuVerdict.crashed;
        }
      }
      _store.write(record);
    }
    return record;
  }

  @override
  bool get isBusy => super.isBusy || (_gpu?.isBusy ?? false);

  @override
  void beginSession() {
    super.beginSession();
    _gpu?.beginSession();
  }

  @override
  void cancelPending() {
    super.cancelPending();
    _gpu?.cancelPending();
  }

  @override
  Future<LocalYoloResult> detectNv21(CameraImage frame, int rotation) async {
    final gpu = _gpu;
    if (gpu == null || race.next == YoloEngine.cpu) {
      final result = await super.detectNv21(frame, rotation);
      _count(YoloEngine.cpu, result);
      return result;
    }
    final waited = Stopwatch()..start();
    final LocalYoloResult result;
    try {
      result = await gpu.detectNv21(frame, rotation);
    } on YoloRequestCancelled {
      rethrow;
    } catch (error) {
      debugPrint('YOLO GPU failed, the CPU takes over: $error');
      _dropGpu(
        (_record?.failures ?? 0) >= 1 ? GpuVerdict.failed : null,
        failed: true,
      );
      if (waited.elapsed > maxRetryAge) rethrow;
      return super.detectNv21(frame, rotation);
    }
    _count(YoloEngine.gpu, result);
    return result;
  }

  void _count(YoloEngine engine, LocalYoloResult result) {
    if (!race.add(engine, result.processingMs)) return;
    final cpuMs = race.cpuMs, gpuMs = race.gpuMs;
    diagnosticLog('OFFLINE YOLO engine race: $summary');
    if (cpuMs != null && gpuMs != null) {
      if (gpuMs > cpuMs * hopeless && race.active == YoloEngine.cpu) {
        _dropGpu(GpuVerdict.slow);
      } else if (_record case final record?) {
        record
          ..cpuMs = cpuMs
          ..gpuMs = gpuMs;
        _store.write(record);
      }
    }
    onEngine?.call('engine', state);
  }

  /// Both engines as written to the session log.
  Map<String, Object?> get state => {
    'active': race.active.name,
    'gpu_precision': _gpuMode,
    'cpu_ms': race.cpuMs?.round(),
    'gpu_ms': race.gpuMs?.round(),
    'gpu_verdicts': {
      for (final MapEntry(:key, :value)
          in (_record?.verdicts ?? const <String, GpuVerdict>{}).entries)
        key: value.name,
    },
  };

  /// Unloads the GPU engine until the next launch, or for good with a
  /// [verdict].
  void _dropGpu(GpuVerdict? verdict, {bool failed = false}) {
    final gpu = _gpu;
    if (gpu == null) return;
    _gpu = null;
    _gaveUp = true;
    race.gpuGone();
    unawaited(gpu.dispose());
    if (_record case final record?) {
      if (failed) record.failures++;
      if (verdict != null) record.verdicts[_gpuMode] = verdict;
      _store.write(record);
    }
    onEngine?.call('gpu_dropped', {
      'precision': _gpuMode,
      'verdict': verdict?.name,
    });
  }

  @override
  Future<void> dispose() async {
    _closed = true;
    final gpu = _gpu;
    _gpu = null;
    await Future.wait([super.dispose(), ?gpu?.dispose()]);
  }
}
