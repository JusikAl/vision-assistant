// CPU benchmark of YOLO pre/postprocessing: frozen reference vs current code.
// Pure Dart, no device. AOT build gives numbers closer to a release APK:
//   dart compile exe tool/bench/yolo_cpu_bench.dart -o build/yolo_cpu_bench.exe
//   build/yolo_cpu_bench.exe
// PC x86-64 timings: absolute values differ on a phone, the ratio is the
// result. TFLite inference itself is not part of this benchmark.
import 'dart:convert';
import 'dart:io';
import 'dart:math' as math;
import 'dart:typed_data';

import 'package:navisense/services/yolo_postprocessor.dart';
import 'package:navisense/services/yolo_preprocessor.dart';

import 'yolo_reference.dart';

double median(List<double> v) => (List.of(v)..sort())[v.length ~/ 2];
double p95(List<double> v) => (List.of(v)..sort())[(v.length * .95).floor()];

Map<String, double> time(
  void Function() body, {
  int warmup = 30,
  int runs = 300,
}) {
  for (var i = 0; i < warmup; i++) {
    body();
  }
  final samples = <double>[];
  final watch = Stopwatch();
  for (var i = 0; i < runs; i++) {
    watch
      ..reset()
      ..start();
    body();
    watch.stop();
    samples.add(watch.elapsedMicroseconds / 1000);
  }
  return {'median_ms': median(samples), 'p95_ms': p95(samples)};
}

void main() {
  final rng = math.Random(1);
  const w = 640, h = 480;
  final nv21 = Uint8List(w * h * 3 ~/ 2);
  for (var i = 0; i < nv21.length; i++) {
    nv21[i] = rng.nextInt(256);
  }
  final buffer = Float32List(3 * 320 * 320);
  const n = YoloPostprocessor.candidatesCount;
  final output = Float32List(YoloPostprocessor.channels * n);
  for (var i = 0; i < output.length; i++) {
    output[i] = i < 4 * n ? rng.nextDouble() : rng.nextDouble() * .3;
  }
  for (var k = 0; k < 60; k++) {
    output[(4 + rng.nextInt(25)) * n + rng.nextInt(n)] =
        .3 + rng.nextDouble() * .6;
  }
  const shape = [1, YoloPostprocessor.channels, n];
  final geometry = prepareYoloInputFromNv21(
    nv21: nv21,
    width: w,
    height: h,
    rowStride: w,
    rotation: 90,
    nhwc: true,
  );
  final detections = YoloPostprocessor.decodeFromFloat32(
    output,
    shape,
    geometry,
  ).length;

  final report = <String, Object>{
    'frame': '${w}x$h NV21, rotation 90, NHWC 320x320 (offline camera path)',
    'detections_in_synthetic_output': detections,
    'preprocess_reference': time(
      () => referencePrepareNv21(
        nv21: nv21,
        width: w,
        height: h,
        rowStride: w,
        rotation: 90,
        nhwc: true,
        outputBuffer: buffer,
      ),
    ),
    'preprocess_optimised': time(
      () => prepareYoloInputFromNv21(
        nv21: nv21,
        width: w,
        height: h,
        rowStride: w,
        rotation: 90,
        nhwc: true,
        outputBuffer: buffer,
      ),
    ),
    'postprocess_reference': time(
      () => ReferencePostprocessor.decodeFromFloat32(output, shape, geometry),
    ),
    'postprocess_optimised': time(
      () => YoloPostprocessor.decodeFromFloat32(output, shape, geometry),
    ),
  };
  final text = const JsonEncoder.withIndent(' ').convert(report);
  stdout.writeln(text);
  File('tool/bench/results/yolo_cpu_bench.json')
    ..createSync(recursive: true)
    ..writeAsStringSync('$text\n');
}
