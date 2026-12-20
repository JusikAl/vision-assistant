// Host-only: writes a check picture of the GPU engine as raw float32 for
// tool/gpu_check_asset.py, from the same function the app uses.
import 'dart:io';

import 'package:navisense/services/yolo_self_check.dart';

void main(List<String> arguments) {
  final [path, width, height, seed] = arguments;
  final input = yoloCheckInput(
    width: int.parse(width),
    height: int.parse(height),
    nhwc: false,
    seed: int.parse(seed),
  );
  File(path).writeAsBytesSync(input.buffer.asUint8List());
}
