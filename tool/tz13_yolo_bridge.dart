// Host-only evaluation: actual production preprocessing and postprocessing.
// Input/output files are reusable scratch buffers, never diagnostic images.
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:navisense/services/yolo_preprocessor.dart';
import 'package:navisense/services/yolo_postprocessor.dart';

void main() {
  PreparedYoloInput? geometry;
  while (true) {
    final line = stdin.readLineSync();
    if (line == null) break;
    try {
      final request = jsonDecode(line) as Map<String, dynamic>;
      final watch = Stopwatch()..start();
      if (request['op'] == 'prepare') {
        geometry = prepareYoloInputFromNv21(
          nv21: File(request['input'] as String).readAsBytesSync(),
          width: request['width'] as int,
          height: request['height'] as int,
          rowStride: request['stride'] as int,
          rotation: 0,
          nhwc: request['nhwc'] as bool,
          side: request['side'] as int? ?? kYoloDefaultInputSide,
          // A rectangular model sends both; a square one only `side`.
          inputWidth: request['input_width'] as int?,
          inputHeight: request['input_height'] as int?,
        );
        final preprocessMs = watch.elapsedMicroseconds / 1000;
        File(request['output'] as String).writeAsBytesSync(geometry.bytes);
        stdout.writeln(
          jsonEncode({
            'preprocess_ms': preprocessMs,
            'scale': geometry.scale,
            'pad_left': geometry.padLeft,
            'pad_top': geometry.padTop,
            'width': geometry.sourceWidth,
            'height': geometry.sourceHeight,
          }),
        );
      } else if (request['op'] == 'decode') {
        final bytes = File(request['input'] as String).readAsBytesSync();
        final tensor = Float32List.view(
          bytes.buffer,
          bytes.offsetInBytes,
          bytes.length ~/ 4,
        );
        watch.reset();
        final detections = YoloPostprocessor.decodeFromFloat32(
          tensor,
          (request['shape'] as List).cast<int>(),
          geometry!,
        );
        final postMs = watch.elapsedMicroseconds / 1000;
        final trace = <Map<String, Object?>>[];
        YoloPostprocessor.decodeFromFloat32(
          tensor,
          (request['shape'] as List).cast<int>(),
          geometry,
          onDecision: trace.add,
        );
        stdout.writeln(
          jsonEncode({
            'detections': detections,
            'decisions': trace,
            'postprocess_ms': postMs,
          }),
        );
      } else {
        throw ArgumentError('Unsupported operation');
      }
    } catch (error) {
      stdout.writeln(jsonEncode({'error': error.toString()}));
    }
  }
}
