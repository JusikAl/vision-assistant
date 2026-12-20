import 'diagnostic_log.dart';

import 'dart:async';
import 'dart:convert';
import 'dart:isolate';
import 'dart:io';
import 'dart:typed_data' show Int16List;

import 'package:camera/camera.dart';
import 'package:camera_android_camerax/camera_android_camerax.dart'
    show sampledFrameFormat;
import 'package:crypto/crypto.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart' show rootBundle;
import 'package:tflite_flutter/tflite_flutter.dart';

import 'yolo_acceleration.dart';
import 'yolo_postprocessor.dart';
import 'yolo_preprocessor.dart';
import 'yolo_self_check.dart';

// One detector engine in its own isolate: by default Android XNNPACK with 4
// threads, enabled after device validation, at a raised thread priority
// (YoloBuildFlags.nice). AdaptiveYoloService adds a second one on the GPU.
// FP16 on the CPU, core pinning and a model file are measurement flags
// (yolo_acceleration.dart), all off by default. The GPU engine asks for
// OpenCL only: the isolate may run on another OS thread for each message,
// which the OpenGL path refuses.

class LocalYoloResult {
  const LocalYoloResult({
    required this.detections,
    required this.imageWidth,
    required this.imageHeight,
    required this.processingMs,
    required this.yoloMs,
    required this.preprocessMs,
    required this.postprocessMs,
    required this.workerMs,
    required this.inputCopyMs,
    required this.isFirstFrame,
    required this.fps,
    this.engine = '',
    this.transferMs = 0,
    this.materializeMs = 0,
    this.outputReadMs = 0,
  });

  final List<Map<String, dynamic>> detections;
  final int imageWidth;
  final int imageHeight;
  final double processingMs;
  final double yoloMs;
  final double preprocessMs;
  final double postprocessMs;
  final double workerMs;
  final double inputCopyMs;
  final bool isFirstFrame;
  final double fps;

  /// [LocalYoloService.engine] that computed it.
  final String engine;
  final double transferMs, materializeMs, outputReadMs;
}

class _WorkerInit {
  const _WorkerInit(
    this.replyPort,
    this.model,
    this.threads,
    this.useXnnpack, {
    required this.fp16,
    required this.pinPerformanceCores,
    required this.gpu,
    required this.nice,
    required this.expectedCheck,
  });
  final SendPort replyPort;
  final TransferableTypedData model;
  final int threads;
  final bool useXnnpack;
  final bool fp16;
  final bool pinPerformanceCores;
  final String gpu;
  final int nice;

  /// The answer to [yoloCheckInput], see LocalYoloService.expectedCheck.
  final TransferableTypedData? expectedCheck;
}

class _WorkerFrame {
  const _WorkerFrame({
    required this.id,
    required this.nv21,
    required this.width,
    required this.height,
    required this.rowStride,
    required this.rotation,
    required this.sampled,
  });

  final int id;
  final TransferableTypedData nv21;

  /// [nv21] holds only the samples of a [YoloSampling], not a whole frame.
  final bool sampled;
  final int width;
  final int height;
  final int rowStride;
  final int rotation;
}

class _PendingFrame {
  _PendingFrame(this.id);
  final int id;
  final Stopwatch elapsed = Stopwatch()..start();
  Timer? slowTimer;

  /// Survives [LocalYoloService.cancelPending]: a cancelled frame still
  /// holds the native slot until the worker answers.
  Timer? hungTimer;

  void stopTimers() {
    slowTimer?.cancel();
    hungTimer?.cancel();
  }

  double transferMs = 0;
  final Completer<LocalYoloResult> completer = Completer<LocalYoloResult>();
}

class YoloRequestCancelled implements Exception {
  const YoloRequestCancelled();
  @override
  String toString() => 'YOLO request cancelled';
}

/// The worker did not answer one frame within
/// [LocalYoloService.hungFrameThreshold] and was stopped; the next
/// initialize() starts a new one.
class YoloWorkerHung extends StateError {
  YoloWorkerHung(Duration after)
    : super('YOLO worker did not answer for ${after.inSeconds} s');
}

/// The engine answered a check picture wrong (yolo_self_check.dart).
class YoloSelfCheckFailed implements Exception {
  const YoloSelfCheckFailed(this.message);
  final String message;
  @override
  String toString() => 'YOLO self-check failed: $message';
}

// The interpreter is created, used and destroyed in the SAME isolate.
void _localYoloWorker(dynamic configuration) {
  final init = configuration as _WorkerInit;
  final priority = init.nice == 0 ? null : ThreadPriority.open();
  if (priority == null) {
    _runYoloWorker(init, null);
  } else {
    // Raised before the delegate exists: its thread pool inherits it.
    priority.run(init.nice, () => _runYoloWorker(init, priority));
  }
}

void _runYoloWorker(_WorkerInit init, ThreadPriority? priority) {
  final nice = init.nice;
  final replyPort = init.replyPort;
  final commands = ReceivePort();
  final expectedCheck = init.expectedCheck?.materialize().asInt16List();

  Interpreter? interpreter;
  Delegate? delegate;
  ThreadAffinity? affinity;
  var pinnedCores = const <int>[], otherCores = const <int>[];
  var engineName = 'cpu';
  Uint8List? modelBytes;
  final initWatch = Stopwatch()..start();
  double warmupMs = 0;
  var frameNumber = 0;
  late final Tensor inputTensor;
  late final Tensor outputTensor;
  late final List<int> outputShape;
  late final bool nhwc;
  // Input size read from the model: square (320, 416, 480, ...) or
  // rectangular (256 wide x 416 high for the portrait frame).
  late final int inputWidth, inputHeight;
  late final Float32List inputBuffer;
  YoloSampling? sampling;

  try {
    final bytes = init.model.materialize().asUint8List();
    modelBytes = bytes;
    // Pin before the delegate exists: its thread pool inherits the mask.
    if (init.pinPerformanceCores) {
      final pinner = affinity = ThreadAffinity.open();
      final cores = performanceCores(readCpuCapacities());
      if (pinner != null) {
        otherCores = pinner.currentCpus();
        if (pinner.pinCurrentThread(cores)) pinnedCores = pinner.currentCpus();
      }
    }
    late final Interpreter engine;
    // Explicit XNNPACK is validated with the pinned Android runtime. Missing
    // symbols or delegate setup errors fall back to the original CPU path;
    // the ready message names the engine actually used.
    Interpreter createEngine(String kind) {
      final options = InterpreterOptions()..threads = init.threads;
      try {
        if (kind.startsWith('gpu')) {
          final gpuOptions = GpuDelegateOptionsV2.liteRtDefaults(
            isPrecisionLossAllowed: kind == 'gpu-fp16',
            sustainedSpeed: true,
            openClOnly: true,
          );
          try {
            delegate = GpuDelegateV2(options: gpuOptions);
          } finally {
            gpuOptions.delete();
          }
        } else if (kind != 'cpu') {
          final delegateOptions = XNNPackDelegateOptions(
            numThreads: init.threads,
            extraFlags: kind == 'xnnpack-fp16' ? xnnpackForceFp16Flag : 0,
          );
          try {
            delegate = XNNPackDelegate(options: delegateOptions);
          } finally {
            delegateOptions.delete();
          }
        }
        final active = delegate;
        if (active != null) {
          if (active.base.address == 0) {
            throw StateError('$kind delegate creation returned null');
          }
          options.addDelegate(active);
        }
        return Interpreter.fromBuffer(bytes, options: options);
      } finally {
        options.delete();
      }
    }

    final requested = Platform.isAndroid
        ? yoloEngineName(
            xnnpack: init.useXnnpack,
            fp16: init.fp16,
            gpu: init.gpu,
          )
        : 'cpu';
    try {
      engine = createEngine(requested);
      engineName = requested;
    } catch (error) {
      // A checked engine is an alternative to one that already works: the
      // float model on the plain CPU path would only waste its memory.
      if (requested == 'cpu' || expectedCheck != null) rethrow;
      delegate?.delete();
      delegate = null;
      debugPrint('OFFLINE $requested fallback to CPU: $error');
      engine = createEngine('cpu');
      engineName = 'cpu-fallback-from-$requested';
    }
    interpreter = engine;

    inputTensor = engine.getInputTensor(0);
    outputTensor = engine.getOutputTensor(0);
    final inputShape = List<int>.from(inputTensor.shape);
    outputShape = List<int>.from(outputTensor.shape);

    if (inputTensor.type != TensorType.float32 ||
        outputTensor.type != TensorType.float32) {
      throw StateError(
        'Only float32 YOLO model is supported. '
        'Input=${inputTensor.type}, output=${outputTensor.type}',
      );
    }

    // NHWC [1, H, W, 3] or NCHW [1, 3, H, W].
    if (inputShape.length == 4 &&
        inputShape[0] == 1 &&
        inputShape[3] == 3 &&
        isSupportedYoloSide(inputShape[1]) &&
        isSupportedYoloSide(inputShape[2])) {
      nhwc = true;
      inputHeight = inputShape[1];
      inputWidth = inputShape[2];
    } else if (inputShape.length == 4 &&
        inputShape[0] == 1 &&
        inputShape[1] == 3 &&
        isSupportedYoloSide(inputShape[2]) &&
        isSupportedYoloSide(inputShape[3])) {
      nhwc = false;
      inputHeight = inputShape[2];
      inputWidth = inputShape[3];
    } else {
      throw StateError('Unsupported YOLO input shape: $inputShape');
    }
    final inputValues = 3 * inputWidth * inputHeight;
    inputBuffer = Float32List(inputValues);

    const channels = YoloPostprocessor.channels;
    final candidates = yoloAnchorCountFor(inputWidth, inputHeight);
    final validOutput =
        outputShape.length == 3 &&
        outputShape[0] == 1 &&
        ((outputShape[1] == channels && outputShape[2] == candidates) ||
            (outputShape[1] == candidates && outputShape[2] == channels));
    if (!validOutput) {
      throw StateError('Unsupported YOLO output shape: $outputShape');
    }

    if (inputTensor.numBytes() != inputValues * 4 ||
        outputTensor.numBytes() != channels * candidates * 4) {
      throw StateError('Unexpected float32 YOLO tensor byte length');
    }

    initWatch.stop();
    void warmUp(Float32List input) {
      inputTensor.data = input.buffer.asUint8List();
      final warmupWatch = Stopwatch()..start();
      engine.invoke();
      warmupMs = warmupWatch.elapsedMicroseconds / 1000;
    }

    if (expectedCheck == null) {
      warmUp(Float32List(inputValues)..fillRange(0, inputValues, 114 / 255));
    } else {
      const pictures = yoloCheckSeeds;
      const values = channels;
      if (outputShape[1] != values ||
          expectedCheck.length != pictures.length * values * candidates) {
        throw StateError('The known answer does not fit $outputShape');
      }
      for (final (i, seed) in pictures.indexed) {
        warmUp(
          yoloCheckInput(
            width: inputWidth,
            height: inputHeight,
            nhwc: nhwc,
            seed: seed,
          ),
        );
        final check = YoloCheckResult.of(
          _float32View(outputTensor.data),
          Int16List.sublistView(
            expectedCheck,
            i * values * candidates,
            (i + 1) * values * candidates,
          ),
        );
        diagnosticLog('OFFLINE YOLO check: engine=$engineName $check');
        if (!check.passed) throw YoloSelfCheckFailed('$engineName, $check');
      }
    }
    diagnosticLog(
      'OFFLINE YOLO ready: engine=$engineName threads=${init.threads} '
      'pinned_cores=${pinnedCores.join(',')}',
    );
    diagnosticLog('OFFLINE YOLO shapes: $inputShape -> $outputShape');
    // The pool threads keep the mask; this thread goes back to the Dart VM.
    affinity?.pinCurrentThread(otherCores);
  } catch (e, st) {
    try {
      affinity?.pinCurrentThread(otherCores);
      interpreter?.close();
      delegate?.delete();
      affinity?.close();
    } catch (_) {}
    replyPort.send({
      'type': 'init_error',
      if (e is YoloSelfCheckFailed) 'checkFailed': e.message,
      'error': e.toString(),
      'stack': st.toString(),
    });
    commands.close();
    return;
  }

  final activeInterpreter = interpreter;
  replyPort.send({
    'type': 'ready',
    'port': commands.sendPort,
    'interpreterInitMs': initWatch.elapsedMicroseconds / 1000,
    'warmupMs': warmupMs,
    'xnnpackActive': delegate is XNNPackDelegate,
    'engine': engineName,
    'pinnedCores': pinnedCores,
    'nice': priority?.current ?? 0,
    'inputWidth': inputWidth,
    'inputHeight': inputHeight,
  });
  // Labels a measurement run; after ready, so preload timing is unchanged.
  final loadedModel = modelBytes;
  modelBytes = null;
  if (appDiagnosticsEnabled) {
    replyPort.send({
      'type': 'model_info',
      'bytes': loadedModel.length,
      'sha256': sha256.convert(loadedModel).toString(),
    });
  }

  void onMessage(dynamic message) {
    if (message == 'dispose') {
      try {
        activeInterpreter.close();
        delegate?.delete();
        affinity?.close();
      } catch (_) {}
      commands.close();
      replyPort.send({'type': 'disposed'});
      return;
    }
    if (message is! _WorkerFrame) return;

    final total = Stopwatch()..start();
    // This message may run on another VM thread than the previous one.
    if (pinnedCores.isNotEmpty) affinity?.pinCurrentThread(pinnedCores);
    try {
      final materializeWatch = Stopwatch()..start();
      final nv21 = message.nv21.materialize().asUint8List();
      materializeWatch.stop();
      final prepWatch = Stopwatch()..start();
      final PreparedYoloInput prepared;
      if (message.sampled) {
        var known = sampling;
        if (known == null ||
            !known.matches(
              message.width,
              message.height,
              message.rotation,
              inputWidth,
              inputHeight,
            )) {
          known = sampling = YoloSampling(
            width: message.width,
            height: message.height,
            rotation: message.rotation,
            inputWidth: inputWidth,
            inputHeight: inputHeight,
          );
        }
        prepared = prepareYoloInputFromSamples(
          samples: nv21,
          sampling: known,
          nhwc: nhwc,
          outputBuffer: inputBuffer,
        );
      } else {
        prepared = prepareYoloInputFromNv21(
          nv21: nv21,
          width: message.width,
          height: message.height,
          rowStride: message.rowStride,
          rotation: message.rotation,
          nhwc: nhwc,
          outputBuffer: inputBuffer,
          inputWidth: inputWidth,
          inputHeight: inputHeight,
        );
      }
      prepWatch.stop();

      final copyWatch = Stopwatch()..start();
      inputTensor.data = prepared.bytes;
      copyWatch.stop();
      final inferenceWatch = Stopwatch()..start();
      activeInterpreter.invoke();
      inferenceWatch.stop();
      final outputWatch = Stopwatch()..start();
      final outputFloat32 = _float32View(outputTensor.data);
      outputWatch.stop();
      final postWatch = Stopwatch()..start();
      final detections = YoloPostprocessor.decodeFromFloat32(
        outputFloat32,
        outputShape,
        prepared,
      );
      postWatch.stop();
      total.stop();

      replyPort.send({
        'type': 'result',
        'id': message.id,
        'ok': true,
        'firstFrame': ++frameNumber == 1,
        'inputCopyMs': copyWatch.elapsedMicroseconds / 1000,
        'materializeMs': materializeWatch.elapsedMicroseconds / 1000,
        'outputReadMs': outputWatch.elapsedMicroseconds / 1000,
        'detections': detections,
        'imageWidth': prepared.sourceWidth,
        'imageHeight': prepared.sourceHeight,
        'processingMs': total.elapsedMicroseconds / 1000.0,
        'yoloMs': inferenceWatch.elapsedMicroseconds / 1000.0,
        'preprocessMs': prepWatch.elapsedMicroseconds / 1000.0,
        'postprocessMs': postWatch.elapsedMicroseconds / 1000.0,
      });
    } catch (e, st) {
      replyPort.send({
        'type': 'result',
        'id': message.id,
        'ok': false,
        'error': e.toString(),
        'stack': st.toString(),
      });
    } finally {
      if (pinnedCores.isNotEmpty) affinity?.pinCurrentThread(otherCores);
    }
  }

  // Each message may run on another VM thread, at that thread's priority.
  commands.listen((dynamic message) {
    if (priority == null) {
      onMessage(message);
    } else {
      priority.run(nice, () => onMessage(message));
    }
  });
}

Float32List _float32View(Uint8List bytes) => Float32List.view(
  bytes.buffer,
  bytes.offsetInBytes,
  bytes.lengthInBytes ~/ Float32List.bytesPerElement,
);

/// Whether [frame] holds only the pixels of a [YoloSampling]. Such a frame is
/// good for the detector, not for a picture.
bool isSampledFrame(CameraImage frame) =>
    frame.format.raw == sampledFrameFormat;

class LocalYoloService {
  static const modelAssetPath = 'assets/models/yolo11n_rod.tflite';

  LocalYoloService({
    this.threads = YoloBuildFlags.threads,
    this.useXnnpack = YoloBuildFlags.xnnpack,
    this.fp16 = YoloBuildFlags.fp16,
    this.pinPerformanceCores = YoloBuildFlags.pinPerformanceCores,
    this.gpu = YoloBuildFlags.gpu,
    this.nice = YoloBuildFlags.nice,
    this.modelFile = YoloBuildFlags.modelFile,
    this.modelAsset = modelAssetPath,
    this.expectedCheck,
    this.slowFrameThreshold = const Duration(seconds: 20),
    this.hungFrameThreshold = const Duration(seconds: 30),
    @visibleForTesting this.modelLoader,
    @visibleForTesting this.workerEntryPoint,
  }) {
    if (threads < 1 || threads > 8) {
      throw ArgumentError.value(threads, 'threads', 'Expected 1..8');
    }
    if (nice < -20 || nice > 19) {
      throw ArgumentError.value(nice, 'nice', 'Expected -20..19');
    }
    if (!yoloGpuModes.contains(gpu)) {
      throw ArgumentError.value(gpu, 'gpu', 'Expected fp32 or fp16');
    }
  }

  final int threads;
  final bool useXnnpack;

  /// Requested nice value of the detector threads, see [YoloBuildFlags.nice].
  final int nice;

  /// Measurement flags, see [YoloBuildFlags]; off in production.
  final bool fp16;
  final bool pinPerformanceCores;
  final String gpu;

  /// A .tflite path on the device instead of [modelAssetPath]; empty for
  /// the asset. A missing file fails initialization (no silent fallback,
  /// so a run never measures another model than it names).
  final String modelFile;

  /// The bundled model this engine runs.
  final String modelAsset;

  /// Loads the known answer of [modelAsset] to the check pictures. With it
  /// initialize() fails with [YoloSelfCheckFailed] when the engine computes
  /// something else, and fails instead of falling back to the plain CPU.
  final Future<ByteData> Function()? expectedCheck;
  final Duration slowFrameThreshold;

  /// A frame unanswered this long means a hung native invoke: without a
  /// restart every later frame would be dropped as "busy" for good.
  final Duration hungFrameThreshold;
  final Future<ByteData> Function()? modelLoader;
  final void Function(dynamic)? workerEntryPoint;
  static const Duration _initTimeout = Duration(seconds: 90);

  bool get isReady => _workerSend != null && !_disposed;
  bool get isBusy => _pending != null;
  double modelLoadMs = 0;
  double interpreterInitMs = 0;
  double warmupInferenceMs = 0;
  bool xnnpackActive = false;

  /// Engine the worker actually built (`xnnpack`, `xnnpack-fp16`,
  /// `gpu-fp16`, `cpu`, `cpu-fallback-from-...`), its pinned cores and
  /// the model input size; set when ready.
  String engine = '';
  List<int> pinnedCores = const [];

  /// Nice value the detector threads really got (0: not raised).
  int activeNice = 0;
  int inputWidth = 0, inputHeight = 0;

  /// Size and SHA-256 of the loaded model; reported after ready in
  /// debug/profile builds (or with APP_DIAGNOSTICS_ENABLED).
  int? modelBytes;
  String? modelSha256;
  final Stopwatch _cadence = Stopwatch();

  Isolate? _isolate;
  SendPort? _workerSend;
  ReceivePort? _receivePort;
  ReceivePort? _errorPort;
  StreamSubscription<dynamic>? _subscription;
  StreamSubscription<dynamic>? _errorSubscription;

  Completer<void>? _ready;
  Completer<void>? _disposeAck;
  _PendingFrame? _pending;
  Future<void>? _starting;

  bool _disposed = false;
  int _nextFrameId = 0;
  int _completedFrames = 0;

  Future<void> initialize() {
    if (_disposed) {
      return Future.error(StateError('Local YOLO was disposed'));
    }
    if (_workerSend != null) return Future.value();
    return _starting ??= _start().whenComplete(() {
      _starting = null;
    });
  }

  Future<void> _start() async {
    final startupWatch = Stopwatch()..start();
    final loadWatch = Stopwatch()..start();
    final modelData = await (modelLoader?.call() ?? _loadModel());
    final check = await expectedCheck?.call();
    modelLoadMs = loadWatch.elapsedMicroseconds / 1000;
    diagnosticLog(
      'OFFLINE INIT model_load_ms=${modelLoadMs.toStringAsFixed(2)}',
    );
    final modelBytes = modelData.buffer.asUint8List(
      modelData.offsetInBytes,
      modelData.lengthInBytes,
    );
    if (_disposed) throw StateError('Local YOLO was disposed');

    final ready = Completer<void>();
    _ready = ready;
    final receive = ReceivePort();
    final errors = ReceivePort();
    _receivePort = receive;
    _errorPort = errors;
    _subscription = receive.listen(_onWorkerMessage);
    _errorSubscription = errors.listen((dynamic event) {
      final reason = event == null
          ? 'YOLO isolate exited unexpectedly'
          : 'YOLO isolate crashed: $event';
      final ack = _disposeAck;
      if (_disposed && ack != null && event == null) {
        if (!ack.isCompleted) ack.complete();
      } else {
        unawaited(_teardown(StateError(reason)));
      }
    });

    try {
      _completedFrames = 0;
      _cadence.reset();
      _cadence.stop();
      _isolate = await Isolate.spawn<dynamic>(
        workerEntryPoint ?? _localYoloWorker,
        _WorkerInit(
          receive.sendPort,
          TransferableTypedData.fromList([modelBytes]),
          threads,
          useXnnpack,
          fp16: fp16,
          pinPerformanceCores: pinPerformanceCores,
          gpu: gpu,
          nice: nice,
          expectedCheck: check == null
              ? null
              : TransferableTypedData.fromList([check]),
        ),
        onError: errors.sendPort,
        onExit: errors.sendPort,
      );
      await ready.future.timeout(_initTimeout);
      diagnosticLog(
        'OFFLINE INIT preload_total_ms='
        '${(startupWatch.elapsedMicroseconds / 1000).toStringAsFixed(2)}',
      );
    } catch (e) {
      await _teardown(e);
      rethrow;
    }
  }

  Future<ByteData> _loadModel() async {
    if (modelFile.isEmpty) return rootBundle.load(modelAsset);
    final bytes = await File(modelFile).readAsBytes();
    return ByteData.sublistView(bytes);
  }

  void _onWorkerMessage(dynamic message) {
    if (message is! Map) return;

    switch (message['type']) {
      case 'ready':
        _workerSend = message['port'] as SendPort;
        xnnpackActive = message['xnnpackActive'] == true;
        interpreterInitMs = (message['interpreterInitMs'] as num).toDouble();
        warmupInferenceMs = (message['warmupMs'] as num).toDouble();
        diagnosticLog(
          'OFFLINE INIT interpreter_init_ms='
          '${interpreterInitMs.toStringAsFixed(2)} '
          'warmup_inference_ms=${warmupInferenceMs.toStringAsFixed(2)} '
          'first_inference=true threads=$threads explicit_xnnpack=$xnnpackActive',
        );
        engine = message['engine'] as String? ?? '';
        pinnedCores = List<int>.from(message['pinnedCores'] as List? ?? []);
        activeNice = message['nice'] as int? ?? 0;
        inputWidth = message['inputWidth'] as int? ?? 0;
        inputHeight = message['inputHeight'] as int? ?? 0;
        // One JSON line per run for tool/yolo_speed_summary.py.
        diagnosticLog(
          'OFFLINE YOLO CONFIG ${jsonEncode({'engine': engine, 'threads': threads, 'requested_fp16': fp16, 'requested_gpu': gpu, 'requested_pin': pinPerformanceCores, 'pinned_cores': pinnedCores, 'nice': activeNice, 'input_width': inputWidth, 'input_height': inputHeight, 'model_file': modelFile})}',
        );
        final ready = _ready;
        if (ready != null && !ready.isCompleted) ready.complete();
        break;

      case 'model_info':
        modelBytes = message['bytes'] as int?;
        modelSha256 = message['sha256'] as String?;
        diagnosticLog(
          'OFFLINE YOLO MODEL ${jsonEncode({'bytes': modelBytes, 'sha256': modelSha256})}',
        );
        break;

      case 'init_error':
        final ready = _ready;
        if (ready != null && !ready.isCompleted) {
          final checkFailed = message['checkFailed'];
          ready.completeError(
            checkFailed is String
                ? YoloSelfCheckFailed(checkFailed)
                : StateError('${message['error']}\n${message['stack']}'),
          );
        }
        break;

      case 'disposed':
        final ack = _disposeAck;
        if (ack != null && !ack.isCompleted) ack.complete();
        break;

      case 'result':
        final pending = _pending;
        if (pending == null || pending.id != message['id']) return;
        _pending = null;
        pending.stopTimers();
        if (pending.completer.isCompleted) return;

        if (message['ok'] == true) {
          final cadenceMs = _cadence.elapsedMicroseconds / 1000;
          _cadence
            ..reset()
            ..start();
          pending.completer.complete(
            LocalYoloResult(
              detections: (message['detections'] as List)
                  .map((item) => Map<String, dynamic>.from(item as Map))
                  .toList(growable: false),
              imageWidth: message['imageWidth'] as int,
              imageHeight: message['imageHeight'] as int,
              processingMs: pending.elapsed.elapsedMicroseconds / 1000,
              workerMs: (message['processingMs'] as num).toDouble(),
              inputCopyMs: (message['inputCopyMs'] as num).toDouble(),
              isFirstFrame: message['firstFrame'] == true,
              fps: cadenceMs > 0 ? 1000 / cadenceMs : 0,
              engine: engine,
              transferMs: pending.transferMs,
              materializeMs:
                  (message['materializeMs'] as num?)?.toDouble() ?? 0,
              outputReadMs: (message['outputReadMs'] as num?)?.toDouble() ?? 0,
              yoloMs: (message['yoloMs'] as num).toDouble(),
              preprocessMs: (message['preprocessMs'] as num).toDouble(),
              postprocessMs: (message['postprocessMs'] as num).toDouble(),
            ),
          );
        } else {
          pending.completer.completeError(
            StateError('${message['error']}\n${message['stack']}'),
          );
        }
        break;
    }
  }

  /// Reset delivered FPS on each Start without reloading the interpreter.
  void beginSession() {
    _cadence
      ..reset()
      ..start();
  }

  /// [frame] is a whole NV21 image, or only the pixels that a [YoloSampling]
  /// for this rotation and model input reads.
  Future<LocalYoloResult> detectNv21(CameraImage frame, int rotation) async {
    if (_disposed || _workerSend == null) {
      throw StateError('Local YOLO is not initialized');
    }
    final sampled = isSampledFrame(frame);
    if ((frame.format.group != ImageFormatGroup.nv21 && !sampled) ||
        frame.planes.length != 1) {
      throw UnsupportedError(
        'Offline YOLO requires a single-plane NV21 CameraImage',
      );
    }
    if (_pending != null) {
      throw StateError('YOLO inference already in flight');
    }

    final plane = frame.planes.first;
    final pending = _PendingFrame(_nextFrameId++);
    _pending = pending;

    try {
      final transferWatch = Stopwatch()..start();
      final transferable = TransferableTypedData.fromList([plane.bytes]);
      pending.transferMs = transferWatch.elapsedMicroseconds / 1000;
      _workerSend!.send(
        _WorkerFrame(
          id: pending.id,
          nv21: transferable,
          width: frame.width,
          height: frame.height,
          rowStride: plane.bytesPerRow,
          rotation: rotation,
          sampled: sampled,
        ),
      );
    } catch (_) {
      if (identical(_pending, pending)) _pending = null;
      rethrow;
    }

    // A timeout cannot cancel a synchronous native invoke. Keep the slot busy
    // until its actual reply; never queue more frames or reload a slow model.
    pending.slowTimer = Timer(slowFrameThreshold, () {
      debugPrint(
        'OFFLINE SLOW frame_id=${pending.id} '
        'elapsed_ms=${pending.elapsed.elapsedMilliseconds} '
        'worker_retained=true frames_dropped_while_busy=true',
      );
    });
    // Only a frame that never answers stops the worker. The killed isolate
    // cannot leave a blocked native call, but a new worker can serve frames.
    pending.hungTimer = Timer(hungFrameThreshold, () {
      if (!identical(_pending, pending)) return;
      debugPrint(
        'OFFLINE HUNG frame_id=${pending.id} '
        'elapsed_ms=${pending.elapsed.elapsedMilliseconds} worker_restart=true',
      );
      unawaited(_teardown(YoloWorkerHung(hungFrameThreshold)));
    });
    final result = await pending.completer.future;
    _completedFrames++;
    if (appDiagnosticsEnabled &&
        (_completedFrames <= 5 || _completedFrames % 10 == 0)) {
      diagnosticLog(
        'OFFLINE PERF frame=$_completedFrames '
        'first_camera_frame=${result.isFirstFrame} '
        'preprocess_ms=${result.preprocessMs.toStringAsFixed(2)} '
        'input_copy_ms=${result.inputCopyMs.toStringAsFixed(2)} '
        'transfer_copy_ms=${result.transferMs.toStringAsFixed(3)} '
        'materialize_ms=${result.materializeMs.toStringAsFixed(3)} '
        'output_view_ms=${result.outputReadMs.toStringAsFixed(3)} '
        'inference_ms=${result.yoloMs.toStringAsFixed(2)} '
        'postprocess_ms=${result.postprocessMs.toStringAsFixed(2)} '
        'worker_total_ms=${result.workerMs.toStringAsFixed(2)} '
        'frame_total_ms=${result.processingMs.toStringAsFixed(2)} '
        'fps=${result.fps.toStringAsFixed(2)}',
      );
    }
    return result;
  }

  // Stop invalidates the caller but does not free the native in-flight slot.
  // The old frame drains in the worker and its result is discarded.
  void cancelPending() {
    final pending = _pending;
    pending?.slowTimer?.cancel(); // hungTimer stays: the slot is still held
    if (pending != null && !pending.completer.isCompleted) {
      pending.completer.completeError(const YoloRequestCancelled());
    }
  }

  Future<void> _teardown([Object? reason]) async {
    final isolate = _isolate;
    final receive = _receivePort;
    final errors = _errorPort;
    final subscription = _subscription;
    final errorSubscription = _errorSubscription;
    final ready = _ready;
    final pending = _pending;
    pending?.stopTimers();

    _isolate = null;
    _workerSend = null;
    _receivePort = null;
    _errorPort = null;
    _subscription = null;
    _errorSubscription = null;
    _ready = null;
    _pending = null;

    isolate?.kill(priority: Isolate.immediate);
    await subscription?.cancel();
    await errorSubscription?.cancel();
    receive?.close();
    errors?.close();

    final error = reason ?? StateError('YOLO worker stopped');
    if (ready != null && !ready.isCompleted) ready.completeError(error);
    if (pending != null && !pending.completer.isCompleted) {
      pending.completer.completeError(error);
    }
  }

  Future<void> dispose() async {
    if (_disposed) return;
    _disposed = true;

    // If disposal races asset loading/spawn, let initialization settle before
    // closing the native interpreter in its owning isolate.
    try {
      await _starting;
    } catch (_) {}
    final worker = _workerSend;
    if (worker != null) {
      final ack = Completer<void>();
      _disposeAck = ack;
      try {
        worker.send('dispose');
        await ack.future.timeout(const Duration(seconds: 30));
      } catch (_) {}
    }
    await _teardown(StateError('Local YOLO was disposed'));
  }
}
