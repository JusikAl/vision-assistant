import 'dart:math' as math;
import 'dart:typed_data';

/// What the camera currently sees, judged from the luma (Y) plane only.
enum FrameQuality { ok, dark, obstructed }

/// Spoken/vibrated transition produced by [FrameQualityMonitor.update].
enum FrameQualityEvent { blinded, stillBlinded, recovered }

/// Statistics of one sampled frame; exposed for diagnostics and tests.
class FrameStats {
  const FrameStats(this.meanLuma, this.lumaStdDev, this.meanGradient);

  final double meanLuma;
  final double lumaStdDev;

  /// Mean absolute horizontal+vertical luma difference between neighbouring
  /// samples: a cheap texture/sharpness measure. A finger, a pocket or a lens
  /// pressed against a surface produce an almost uniform image.
  final double meanGradient;

  FrameQuality classify() {
    if (meanLuma < FrameQualityMonitor.darkLuma) return FrameQuality.dark;
    if (meanGradient < FrameQualityMonitor.minGradient &&
        lumaStdDev < FrameQualityMonitor.maxUniformStdDev) {
      return FrameQuality.obstructed;
    }
    return FrameQuality.ok;
  }
}

/// Detects a "blind" camera (covered lens, darkness, phone in a pocket).
///
/// Without this, YOLO silently returns no detections and the user may believe
/// the path is clear. The check samples a sparse grid of the NV21 Y plane, so
/// it costs well under a millisecond per call and needs no extra copies.
class FrameQualityMonitor {
  FrameQualityMonitor({DateTime Function()? clock})
    : _clock = clock ?? DateTime.now;

  /// Thresholds are deliberately conservative (false "blind" alarms are
  /// annoying; a missed one is the status quo). Calibrate in field tests.
  static const darkLuma = 22.0;
  static const minGradient = 2.2;
  static const maxUniformStdDev = 10.0;

  /// Bad frames must persist this long before the first alert.
  static const confirmAfter = Duration(milliseconds: 1500);

  /// While still blind, remind the user this often.
  static const repeatEvery = Duration(seconds: 12);

  /// Analyse at most this often; the camera delivers 15-30 fps.
  static const sampleEvery = Duration(milliseconds: 250);

  static const _grid = 48;

  final DateTime Function() _clock;
  DateTime? _lastSample;
  DateTime? _badSince;
  DateTime? _lastAlert;
  bool _blind = false;
  FrameQuality _quality = FrameQuality.ok;
  FrameStats? _lastStats;

  bool get isBlind => _blind;
  FrameQuality get quality => _quality;
  FrameStats? get lastStats => _lastStats;

  /// Whether a new frame should be passed to [update] now.
  bool get wantsFrame {
    final last = _lastSample;
    return last == null || _clock().difference(last) >= sampleEvery;
  }

  void reset() {
    _lastSample = _badSince = _lastAlert = null;
    _blind = false;
    _quality = FrameQuality.ok;
    _lastStats = null;
  }

  /// Samples an NV21 (or any planar Y-first) buffer.
  ///
  /// [frameWidth] and [frameHeight] are given when the buffer holds only some
  /// columns and rows of a frame: the compared pixels then lie as far apart
  /// in the frame as without it, so the limits keep their meaning.
  static FrameStats measure(
    Uint8List luma, {
    required int width,
    required int height,
    required int rowStride,
    int? frameWidth,
    int? frameHeight,
  }) {
    if (width < 2 || height < 2 || luma.length < rowStride * (height - 1)) {
      return const FrameStats(0, 0, 0);
    }
    final stepX = _step(width, frameWidth ?? width);
    final stepY = _step(height, frameHeight ?? height);
    var count = 0;
    var sum = 0.0;
    var sumSq = 0.0;
    var gradient = 0.0;
    var gradientCount = 0;
    for (var y = 0; y + stepY < height; y += stepY) {
      final row = y * rowStride;
      final below = (y + stepY) * rowStride;
      for (var x = 0; x + stepX < width; x += stepX) {
        final v = luma[row + x];
        sum += v;
        sumSq += v * v;
        count++;
        gradient +=
            (v - luma[row + x + stepX]).abs() + (v - luma[below + x]).abs();
        gradientCount += 2;
      }
    }
    if (count == 0) return const FrameStats(0, 0, 0);
    final mean = sum / count;
    final variance = math.max(0.0, sumSq / count - mean * mean);
    return FrameStats(mean, math.sqrt(variance), gradient / gradientCount);
  }

  static int _step(int size, int frameSize) =>
      math.max(1, ((frameSize ~/ _grid) * size / frameSize).round());

  /// Feeds one frame's statistics; returns an event when the user should be
  /// told something, otherwise null.
  FrameQualityEvent? update(FrameStats stats) {
    final now = _clock();
    _lastSample = now;
    _lastStats = stats;
    _quality = stats.classify();
    if (_quality == FrameQuality.ok) {
      _badSince = null;
      if (_blind) {
        _blind = false;
        _lastAlert = null;
        return FrameQualityEvent.recovered;
      }
      return null;
    }
    _badSince ??= now;
    if (now.difference(_badSince!) < confirmAfter) return null;
    if (!_blind) {
      _blind = true;
      _lastAlert = now;
      return FrameQualityEvent.blinded;
    }
    if (now.difference(_lastAlert!) >= repeatEvery) {
      _lastAlert = now;
      return FrameQualityEvent.stillBlinded;
    }
    return null;
  }

  static String messageFor(
    FrameQualityEvent event,
    FrameQuality quality,
  ) => switch (event) {
    FrameQualityEvent.recovered => 'Камера снова видит.',
    _ when quality == FrameQuality.dark =>
      'Внимание. Камера ничего не видит: слишком темно или объектив закрыт.',
    _ => 'Внимание. Камера ничего не видит. Проверьте, не закрыт ли объектив.',
  };
}
