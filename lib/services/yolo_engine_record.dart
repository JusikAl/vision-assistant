import 'dart:convert';
import 'dart:io';

import 'package:flutter/services.dart';

import 'beta_diagnostics.dart';

/// What this phone's GPU did with the detector, kept between launches.
///
/// A graphics driver can also crash the whole app, and then no code is left
/// to react. So [opening] is on disk before the driver is touched: a launch
/// that still finds it knows that the previous one ended there.
class GpuRecord {
  GpuRecord(this.key);

  /// App installation and Android build: an update of either starts afresh.
  final String key;

  /// Per precision (`fp16`, `fp32`): why it is usable or not.
  final Map<String, GpuVerdict> verdicts = {};

  /// The precision being opened now.
  String? opening;

  /// Openings in a row that the app did not survive, for whatever reason.
  int unfinished = 0;

  /// Times the engine stopped answering while detection ran.
  int failures = 0;

  /// Median frame times of the last comparison.
  double? cpuMs, gpuMs;

  /// When the GPU last started to work, milliseconds since the epoch.
  int? usedAt;

  static GpuRecord parse(String text, String key) {
    final record = GpuRecord(key);
    final data = jsonDecode(text);
    if (data is! Map || data['key'] != key) return record;
    for (final entry in (data['verdicts'] as Map).entries) {
      record.verdicts['${entry.key}'] = GpuVerdict.values.byName(
        '${entry.value}',
      );
    }
    return record
      ..opening = data['opening'] as String?
      ..unfinished = data['unfinished'] as int
      ..failures = data['failures'] as int
      ..cpuMs = (data['cpu_ms'] as num?)?.toDouble()
      ..gpuMs = (data['gpu_ms'] as num?)?.toDouble()
      ..usedAt = data['used_at'] as int?;
  }

  Map<String, Object?> toJson() => {
    'key': key,
    'verdicts': {for (final e in verdicts.entries) e.key: e.value.name},
    'opening': opening,
    'unfinished': unfinished,
    'failures': failures,
    'cpu_ms': cpuMs,
    'gpu_ms': gpuMs,
    'used_at': usedAt,
  };
}

enum GpuVerdict {
  /// Opened and gave the expected answer.
  works('исправно'),

  /// Opened and computed a check picture wrong.
  wrong('считает неверно'),

  /// No driver, or it refused the model.
  unavailable('недоступно'),

  /// The app died in it.
  crashed('сбой драйвера'),

  /// Stopped answering during detection more than once.
  failed('перестало отвечать'),

  /// Much slower than the CPU: not worth its memory.
  slow('медленнее процессора');

  const GpuVerdict(this.text);

  /// For the diagnostics page.
  final String text;

  bool get usable => this == works;
}

/// The phone's side of [GpuRecord]: where it is kept and whether the last
/// crash happened in the graphics driver.
class GpuRecordStore {
  GpuRecordStore({this.directory, this.key});

  /// Given in tests; otherwise asked from Android once.
  String? directory, key;
  static const _channel = MethodChannel('navisense/device');
  static const _file = 'yolo-gpu.json';

  /// Libraries of the GPU engine and of Qualcomm's and ARM's OpenCL drivers.
  static final _gpuLibrary = RegExp(
    r'tensorflowlite_gpu|OpenCL|llvm-qcom|llvm-glnext|libCB\.so|libgsl\.so|libGLES_mali|mali',
  );

  /// Null where there is no Android side (tests, desktop): no GPU then.
  Future<GpuRecord?> read() async {
    if (directory == null || key == null) {
      try {
        final host = await _channel.invokeMapMethod<String, String>(
          'engineHost',
        );
        directory = host?['directory'];
        key = host?['key'];
      } on MissingPluginException {
        return null;
      } on PlatformException {
        return null;
      }
      if (directory == null || key == null) return null;
    }
    try {
      return GpuRecord.parse(
        File('$directory/$_file').readAsStringSync(),
        key!,
      );
    } catch (_) {
      return GpuRecord(key!); // No file yet, or a damaged one.
    }
  }

  /// Synchronous and flushed: the next thing may be a driver crash. False
  /// when it could not be written; the driver must not be opened then.
  bool write(GpuRecord record) {
    try {
      File('$directory/$_file')
          .writeAsStringSync(jsonEncode(record.toJson()), flush: true);
      return true;
    } catch (_) {
      return false;
    }
  }

  /// Whether Android recorded a library crash after [since]; with
  /// [inGpuLibrary] only one with a graphics library on its stack.
  Future<bool> crashedSince(int since, {required bool inGpuLibrary}) async {
    try {
      final crash = LastCrash.parse(await BetaPlatform().lastCrash());
      final at = crash?.time;
      return crash?.kind == 'native' &&
          at != null &&
          at.millisecondsSinceEpoch >= since &&
          (!inGpuLibrary || crash!.libraries.any(_gpuLibrary.hasMatch));
    } catch (_) {
      return false;
    }
  }
}
