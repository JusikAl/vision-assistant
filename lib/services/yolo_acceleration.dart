import 'dart:ffi';
import 'dart:io';

import 'package:ffi/ffi.dart';

/// Build-time options of the on-device detector for speed measurements on a
/// phone (`--dart-define=...`). The defaults are the production path:
/// XNNPACK with 4 threads, FP32 arithmetic, cores chosen by the scheduler,
/// the bundled model. tool/yolo_speed_matrix.ps1 runs them one by one.
abstract final class YoloBuildFlags {
  static const threads = int.fromEnvironment('YOLO_THREADS', defaultValue: 4);
  static const xnnpack = bool.fromEnvironment(
    'YOLO_XNNPACK',
    defaultValue: true,
  );

  /// XNNPACK computes FP32 operators in FP16 (ARMv8.2 phones).
  static const fp16 = bool.fromEnvironment('YOLO_FP16');

  /// Worker threads run only on the cores faster than the efficiency cluster.
  static const pinPerformanceCores = bool.fromEnvironment('YOLO_PIN_BIG');

  /// `fp32` or `fp16`: the LiteRT GPU delegate instead of XNNPACK.
  static const gpu = String.fromEnvironment('YOLO_GPU');

  /// A .tflite file on the phone used instead of the bundled asset.
  static const modelFile = String.fromEnvironment('YOLO_MODEL_FILE');
}

/// GPU delegate choices accepted by [YoloBuildFlags.gpu].
const yoloGpuModes = {'', 'fp32', 'fp16'};

/// XNNPACK's TFLITE_XNNPACK_DELEGATE_FLAG_FORCE_FP16 (LiteRT 1.4.0
/// tflite/delegates/xnnpack/xnnpack_delegate.h).
const xnnpackForceFp16Flag = 0x00000004;

/// Short name of the requested engine, written to every measurement log.
String yoloEngineName({
  required bool xnnpack,
  required bool fp16,
  required String gpu,
}) {
  if (gpu.isNotEmpty) return 'gpu-$gpu';
  if (!xnnpack) return 'cpu';
  return fp16 ? 'xnnpack-fp16' : 'xnnpack';
}

/// The cores whose `cpu_capacity` is above the slowest cores, that is all
/// clusters except the efficiency one. Empty when the cores are all equal
/// or nothing is known: there is nothing to pin to.
List<int> performanceCores(Map<int, int> capacityByCpu) {
  if (capacityByCpu.isEmpty) return const [];
  final lowest = capacityByCpu.values.reduce((a, b) => a < b ? a : b);
  final faster = [
    for (final entry in capacityByCpu.entries)
      if (entry.value > lowest) entry.key,
  ]..sort();
  return faster;
}

/// `cpu_capacity` of every core the kernel lists (Android exposes it; the
/// voice bridge reads the same files to put Vosk on the efficiency cores).
Map<int, int> readCpuCapacities({String root = '/sys/devices/system/cpu'}) {
  final capacities = <int, int>{};
  for (var cpu = 0; cpu < 64; cpu++) {
    if (!Directory('$root/cpu$cpu').existsSync()) break;
    final file = File('$root/cpu$cpu/cpu_capacity');
    if (!file.existsSync()) continue;
    final value = int.tryParse(file.readAsStringSync().trim());
    if (value != null) capacities[cpu] = value;
  }
  return capacities;
}

typedef _AffinityNative = Int32 Function(Int32, IntPtr, Pointer<Uint8>);
typedef _AffinityDart = int Function(int, int, Pointer<Uint8>);

/// CPU affinity of the calling OS thread through libc. Threads created by
/// this thread afterwards (the XNNPACK and TFLite thread pools) inherit the
/// mask, so pin before the interpreter is built and again before each
/// invoke: a Dart isolate may move to another VM thread between messages.
class ThreadAffinity {
  ThreadAffinity._(this._set, this._get) : _mask = calloc<Uint8>(_maskBytes);

  /// Android only; null where libc or the calls are missing.
  static ThreadAffinity? open() {
    if (!Platform.isAndroid) return null;
    try {
      final libc = DynamicLibrary.open('libc.so');
      return ThreadAffinity._(
        libc.lookupFunction<_AffinityNative, _AffinityDart>(
          'sched_setaffinity',
        ),
        libc.lookupFunction<_AffinityNative, _AffinityDart>(
          'sched_getaffinity',
        ),
      );
    } catch (_) {
      return null;
    }
  }

  // bionic's cpu_set_t on 64-bit: 1024 bits.
  static const _maskBytes = 128;
  final _AffinityDart _set, _get;
  final Pointer<Uint8> _mask;
  bool _closed = false;

  /// True when the kernel accepted the mask (it may still narrow it to the
  /// app's cpuset; [currentCpus] shows the result).
  bool pinCurrentThread(List<int> cpus) {
    if (_closed || cpus.isEmpty) return false;
    for (var i = 0; i < _maskBytes; i++) {
      _mask[i] = 0;
    }
    for (final cpu in cpus) {
      if (cpu < 0 || cpu >= _maskBytes * 8) continue;
      _mask[cpu >> 3] |= 1 << (cpu & 7);
    }
    return _set(0, _maskBytes, _mask) == 0;
  }

  /// The cores the calling thread may run on now.
  List<int> currentCpus() {
    if (_closed || _get(0, _maskBytes, _mask) != 0) return const [];
    return [
      for (var cpu = 0; cpu < _maskBytes * 8; cpu++)
        if (_mask[cpu >> 3] & (1 << (cpu & 7)) != 0) cpu,
    ];
  }

  void close() {
    if (_closed) return;
    _closed = true;
    calloc.free(_mask);
  }
}
