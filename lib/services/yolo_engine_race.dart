/// The two engines that can run the detector on the phone.
enum YoloEngine { cpu, gpu }

/// Picks the faster engine from the time of real camera frames.
///
/// Which one wins depends on the phone and on the moment: the camera, the
/// voice models and the detector compete for the CPU cores, and a hot phone
/// slows them down. So nothing is assumed: the other engine gets
/// [sampleFrames] frames, and the faster one goes on. A tried engine answers
/// its frames like the active one, so no warning is lost while measuring.
class EngineRace {
  EngineRace({Duration Function()? clock, int warmUpFrames = 45})
    : _clock = clock ?? _stopwatchClock(),
      _settle = warmUpFrames;

  static Duration Function() _stopwatchClock() {
    final watch = Stopwatch()..start();
    return () => watch.elapsed;
  }

  static const sampleFrames = 15;

  /// Frames after a switch that are not counted: the first ones pay for
  /// cold caches and a core or GPU that still runs slowly.
  static const settleFrames = 2;

  /// The other engine is tried again at most this often, and only when the
  /// active one has become slower than the other one was.
  static const rematchAfter = Duration(seconds: 60);

  /// Smaller differences are noise: an engine is replaced only by one that is
  /// this many times faster.
  static const margin = 1.1;

  final Duration Function() _clock;
  final List<double> _times = [];
  final Map<YoloEngine, double> _known = {};
  YoloEngine _active = YoloEngine.cpu;
  YoloEngine? _trial;
  bool _gpuReady = false;

  // Detection starts together with the camera, the voice and the first
  // warnings: the first seconds say nothing about the CPU. On a CPH2727 they
  // made it look slower than a GPU that then held it back for a minute.
  int _settle;
  Duration _decidedAt = Duration.zero;

  /// The engine chosen so far, without a running trial.
  YoloEngine get active => _active;

  /// The engine for the next frame.
  YoloEngine get next => _trial ?? _active;

  /// Median frame time of each engine measured last, in milliseconds.
  double? get cpuMs => _known[YoloEngine.cpu];
  double? get gpuMs => _known[YoloEngine.gpu];

  /// The GPU engine is loaded and checked. With the times of an earlier run
  /// the winner of that run starts at once.
  void gpuReady({double? cpuMs, double? gpuMs}) {
    _gpuReady = true;
    if (cpuMs == null || gpuMs == null) return;
    _known.putIfAbsent(YoloEngine.cpu, () => cpuMs);
    _known[YoloEngine.gpu] = gpuMs;
    _choose(gpuMs <= _known[YoloEngine.cpu]! ? YoloEngine.gpu : YoloEngine.cpu);
  }

  /// The GPU engine failed or was unloaded.
  void gpuGone() {
    _gpuReady = false;
    _known.remove(YoloEngine.gpu);
    _choose(YoloEngine.cpu);
  }

  /// One frame of [engine] took [ms]. True when a trial has just ended.
  bool add(YoloEngine engine, double ms) {
    if (engine != next) return false;
    if (_settle > 0) {
      _settle--;
      return false;
    }
    _times.add(ms);
    if (_times.length > sampleFrames) _times.removeAt(0);
    if (_times.length < sampleFrames) return false;
    final median = ([..._times]..sort())[sampleFrames ~/ 2];
    _known[engine] = median;

    if (_trial != null) {
      _choose(median * margin <= _known[_active]! ? engine : _active);
      return true;
    }
    if (!_gpuReady) return false;
    final other = engine == YoloEngine.cpu ? YoloEngine.gpu : YoloEngine.cpu;
    final otherMs = _known[other];
    if (otherMs == null ||
        (_clock() - _decidedAt >= rematchAfter && median > otherMs * margin)) {
      _trial = other;
      _restart();
    }
    return false;
  }

  void _choose(YoloEngine engine) {
    _active = engine;
    _trial = null;
    _decidedAt = _clock();
    _restart();
  }

  void _restart() {
    _times.clear();
    _settle = settleFrames;
  }
}
