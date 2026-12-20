import 'package:camera/camera.dart';

import 'local_yolo_service.dart';

/// One detector setting of a measurement run, written `t4`, `t3-big`,
/// `t4-big-n10` (threads, fast cores only, nice -10) or `gpu-fp16`.
class YoloSetting {
  const YoloSetting._(this.name, this.threads, this.big, this.nice, this.gpu);

  factory YoloSetting.parse(String name) {
    if (name == 'gpu-fp16' || name == 'gpu-fp32') {
      return YoloSetting._(name, 4, false, -4, name.substring(4));
    }
    final match = RegExp(r'^t([1-8])(-big)?(?:-n(\d+))?$').firstMatch(name);
    if (match == null) throw ArgumentError.value(name, 'YOLO_SWEEP');
    return YoloSetting._(
      name,
      int.parse(match[1]!),
      match[2] != null,
      -int.parse(match[3] ?? '4'),
      '',
    );
  }

  final String name, gpu;
  final int threads, nice;
  final bool big;
}

/// Measurement builds only (`--dart-define=YOLO_SWEEP=t4,t4-big,...`): the
/// settings take turns every [slice] of the same run, so all of them meet the
/// same heat, scene and background work, with one build and one update of the
/// app. The session log names the setting of every frame;
/// results/gpu_engine/session_speed.py compares them.
class YoloSweepService extends LocalYoloService {
  factory YoloSweepService(String spec) => YoloSweepService._([
    for (final name in spec.split(',')) YoloSetting.parse(name.trim()),
  ]);

  YoloSweepService._(this.settings) : super(gpu: '', modelFile: '');

  static const slice = Duration(seconds: 8);

  final List<YoloSetting> settings;
  final _engines = <LocalYoloService>[];
  final _clock = Stopwatch();

  @override
  Future<void> initialize() async {
    // The inherited engine only answers isReady and the input size.
    await super.initialize();
    for (final s in settings.skip(_engines.length)) {
      final engine = s.gpu.isEmpty
          ? LocalYoloService(
              threads: s.threads,
              pinPerformanceCores: s.big,
              nice: s.nice,
            )
          : LocalYoloService(
              gpu: s.gpu,
              pinPerformanceCores: false,
              modelAsset: 'assets/models/yolo11n_rod_float.tflite',
            );
      await engine.initialize();
      engine.engine = s.name;
      _engines.add(engine);
    }
  }

  @override
  bool get isBusy => _engines.any((e) => e.isBusy);

  @override
  void beginSession() {
    _clock
      ..reset()
      ..start();
    for (final engine in _engines) {
      engine.beginSession();
    }
  }

  @override
  void cancelPending() {
    for (final engine in _engines) {
      engine.cancelPending();
    }
  }

  @override
  Future<LocalYoloResult> detectNv21(CameraImage frame, int rotation) {
    final turn = _clock.elapsedMilliseconds ~/ slice.inMilliseconds;
    return _engines[turn % _engines.length].detectNv21(frame, rotation);
  }

  @override
  Future<void> dispose() async {
    await Future.wait([
      super.dispose(),
      for (final engine in _engines) engine.dispose(),
    ]);
  }
}
