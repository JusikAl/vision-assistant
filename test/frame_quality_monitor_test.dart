import 'dart:math';
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:yolo_live_detection/services/frame_quality_monitor.dart';

const w = 640, h = 480, stride = 704; // padded rows like real NV21 buffers

Uint8List frame(int Function(int x, int y) luma) {
  final bytes = Uint8List(stride * h * 3 ~/ 2);
  for (var y = 0; y < h; y++) {
    for (var x = 0; x < w; x++) {
      bytes[y * stride + x] = luma(x, y).clamp(0, 255);
    }
    // Row padding must be ignored: fill it with noise.
    for (var x = w; x < stride; x++) {
      bytes[y * stride + x] = (x * 37) & 0xff;
    }
  }
  return bytes;
}

FrameStats stats(Uint8List bytes) =>
    FrameQualityMonitor.measure(bytes, width: w, height: h, rowStride: stride);

void main() {
  final random = Random(7);
  final street = frame(
    (x, y) => 60 + ((x ~/ 20 + y ~/ 15) % 4) * 40 + random.nextInt(20),
  );
  final dark = frame((x, y) => 6 + random.nextInt(6));
  final finger = frame((x, y) => 120 + (x + y) ~/ 160); // bright but uniform
  final evenWall = frame((x, y) => 140 + random.nextInt(4));

  test('textured scene is ok, darkness and covered lens are not', () {
    expect(stats(street).classify(), FrameQuality.ok);
    expect(stats(dark).classify(), FrameQuality.dark);
    expect(stats(finger).classify(), FrameQuality.obstructed);
    expect(stats(evenWall).classify(), FrameQuality.obstructed);
  });

  test('too-short buffers never throw', () {
    expect(
      FrameQualityMonitor.measure(
        Uint8List(10),
        width: w,
        height: h,
        rowStride: stride,
      ).classify(),
      FrameQuality.dark,
    );
  });

  test('alerts only after the blind state persists, repeats, recovers', () {
    var now = DateTime(2026);
    final monitor = FrameQualityMonitor(clock: () => now);
    final blind = stats(dark);
    final ok = stats(street);

    expect(monitor.update(blind), isNull); // first bad frame: not yet
    now = now.add(const Duration(milliseconds: 1000));
    expect(monitor.update(blind), isNull);
    expect(monitor.update(ok), isNull); // a brief flicker resets the timer
    now = now.add(const Duration(milliseconds: 1000));
    expect(monitor.update(blind), isNull);
    now = now.add(FrameQualityMonitor.confirmAfter);
    expect(monitor.update(blind), FrameQualityEvent.blinded);
    expect(monitor.isBlind, isTrue);
    now = now.add(const Duration(seconds: 2));
    expect(monitor.update(blind), isNull); // no spam
    now = now.add(FrameQualityMonitor.repeatEvery);
    expect(monitor.update(blind), FrameQualityEvent.stillBlinded);
    expect(monitor.update(ok), FrameQualityEvent.recovered);
    expect(monitor.isBlind, isFalse);
    expect(monitor.update(ok), isNull);
  });

  test('sampling is rate limited', () {
    var now = DateTime(2026);
    final monitor = FrameQualityMonitor(clock: () => now);
    expect(monitor.wantsFrame, isTrue);
    monitor.update(stats(street));
    expect(monitor.wantsFrame, isFalse);
    now = now.add(FrameQualityMonitor.sampleEvery);
    expect(monitor.wantsFrame, isTrue);
  });

  test('messages are Russian and distinguish darkness', () {
    expect(
      FrameQualityMonitor.messageFor(
        FrameQualityEvent.blinded,
        FrameQuality.dark,
      ),
      contains('темно'),
    );
    expect(
      FrameQualityMonitor.messageFor(
        FrameQualityEvent.blinded,
        FrameQuality.obstructed,
      ),
      contains('объектив'),
    );
    expect(
      FrameQualityMonitor.messageFor(
        FrameQualityEvent.recovered,
        FrameQuality.ok,
      ),
      'Камера снова видит.',
    );
  });
}
