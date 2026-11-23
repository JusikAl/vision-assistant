import 'dart:async';
import 'dart:convert';
import 'dart:isolate';

import 'package:camera/camera.dart';
import 'package:camera_android_camerax/camera_android_camerax.dart';
import 'package:flutter/material.dart';
import 'package:flutter/foundation.dart'
    show defaultTargetPlatform, kReleaseMode;
import 'package:flutter/services.dart';
import 'package:web_socket_channel/web_socket_channel.dart';

import 'app_config.dart';
import 'object_labels.dart';
import 'wake_word_service.dart';
import 'services/beta_diagnostics.dart';
import 'beta_diagnostics_page.dart';
import 'safety_tts_service.dart';
import 'services/detection_mode_manager.dart';
import 'services/local_yolo_service.dart';
import 'services/voice_command_parser.dart';
import 'services/voice_command_handler.dart';
import 'services/vosk_service.dart';
import 'services/voice_command_router.dart';
import 'services/vlm_service.dart';
import 'services/nv21_jpeg_encoder.dart';
import 'services/performance_report.dart';

// ==========================================
// FRAME ENCODER ISOLATE
// ==========================================

void _encoderIsolateEntry(SendPort mainPort) {
  final receivePort = ReceivePort();

  mainPort.send(receivePort.sendPort);

  receivePort.listen((dynamic message) {
    try {
      final job = message as List<dynamic>;

      final data = (job[0] as TransferableTypedData)
          .materialize()
          .asUint8List();

      final width = job[1] as int;
      final height = job[2] as int;
      final stride = job[3] as int;
      final rotation = job[4] as int;

      final maxDimension = job[5] as int;

      final jpeg = encodeNv21Jpeg(
        data,
        width,
        height,
        stride,
        rotation,
        maxDimension: maxDimension,
      );

      mainPort.send([true, jpeg]);
    } catch (error) {
      mainPort.send([false, error.toString()]);
    }
  });
}

// ==========================================
// FRAME ENCODER
// ==========================================

class _FrameEncoder {
  Isolate? _isolate;
  ReceivePort? _receivePort;
  StreamSubscription<dynamic>? _receiveSubscription;

  SendPort? _sendPort;
  Completer<Uint8List>? _pending;
  Future<void>? _starting;

  bool _disposed = false;
  bool get isBusy => _pending != null;

  Future<void> start() {
    if (_disposed) {
      return Future.error(StateError('Encoder already disposed'));
    }

    return _starting ??= _initialize();
  }

  Future<void> _initialize() async {
    final ready = Completer<SendPort>();

    _receivePort = ReceivePort();

    _receiveSubscription = _receivePort!.listen((dynamic message) {
      if (message is SendPort) {
        if (!ready.isCompleted) {
          ready.complete(message);
        }
        return;
      }

      if (message is List && message.length == 2) {
        final request = _pending;
        _pending = null;

        if (request == null || request.isCompleted) {
          return;
        }

        if (message[0] == true) {
          request.complete(message[1] as Uint8List);
        } else {
          request.completeError(StateError(message[1].toString()));
        }
      }
    });

    _isolate = await Isolate.spawn<SendPort>(
      _encoderIsolateEntry,
      _receivePort!.sendPort,
    );

    _sendPort = await ready.future;
  }

  Future<Uint8List> encode(
    CameraImage frame,
    int rotation, {
    int maxDimension = 960,
  }) {
    if (_disposed || _sendPort == null || _pending != null) {
      return Future.error(StateError('Encoder is unavailable'));
    }

    if (frame.format.group != ImageFormatGroup.nv21 ||
        frame.planes.length != 1) {
      return Future.error(UnsupportedError('Expected single-plane NV21'));
    }

    final pending = Completer<Uint8List>();
    _pending = pending;

    try {
      final plane = frame.planes.first;

      final payload = TransferableTypedData.fromList([plane.bytes]);

      _sendPort!.send([
        payload,
        frame.width,
        frame.height,
        plane.bytesPerRow,
        rotation,
        maxDimension,
      ]);
    } catch (error, stackTrace) {
      _pending = null;
      pending.completeError(error, stackTrace);
    }

    return pending.future;
  }

  void dispose() {
    _disposed = true;

    final pending = _pending;
    _pending = null;

    if (pending != null && !pending.isCompleted) {
      pending.completeError(StateError('Encoder disposed'));
    }

    unawaited(_receiveSubscription?.cancel());
    _receivePort?.close();

    _isolate?.kill(priority: Isolate.immediate);
    _sendPort = null;
  }
}

// ==========================================
// LIVE CAMERA PAGE
// ==========================================

class LiveCameraPage extends StatefulWidget {
  const LiveCameraPage({super.key});

  @override
  State<LiveCameraPage> createState() => _LiveCameraPageState();
}

class _LiveCameraPageState extends State<LiveCameraPage>
    with WidgetsBindingObserver {
  CameraController? controller;
  Future<void>? _cameraInitialization;

  WebSocketChannel? socket;
  StreamSubscription<dynamic>? subscription;

  Timer? responseTimeout;

  final _encoder = _FrameEncoder();
  final DetectionModeManager _modeManager = DetectionModeManager();
  final LocalYoloService _localYolo = LocalYoloService();
  Timer? _reconnectTimer;
  bool _reconnecting = false;
  bool _offlineOnly = const bool.fromEnvironment(
    'OFFLINE_ONLY',
    defaultValue: true,
  );
  String _offlineModelStatus = 'загрузка';
  int _session = 0;
  Stopwatch? _detectStartup;
  bool _awaitingFirstResult = false;
  // One in-flight inference provides backpressure; avoid additional delay.
  static const int _offlineFrameIntervalMs = 60;
  double offlinePreprocessMs = 0;
  double offlinePostprocessMs = 0;

  final _performance = PerformanceReport();
  final BetaDiagnostics _beta = BetaDiagnostics();
  Timer? _wakeRetry;
  int _wakeRetries = 0;
  bool _speechOwnsAudio = false;
  static const _wakeEnabled = bool.fromEnvironment(
    'OWW_ENABLED',
    defaultValue: true,
  );
  final WakeWordService _wake = WakeWordService();
  bool _foreground = true;
  bool _wakeDiagnosticsSuspended = false;
  Timer? _wakeResume;

  void _resumeWake() {
    _wakeResume?.cancel();
    if (!_wakeEnabled ||
        _wakeDiagnosticsSuspended ||
        !_foreground ||
        !mounted ||
        _speechOwnsAudio ||
        processingVoiceCommand) {
      return;
    }
    // Acoustic tail guard after TTS. The native frontend resets and warms up.
    _wakeResume = Timer(const Duration(milliseconds: 350), () {
      if (!mounted ||
          _wakeDiagnosticsSuspended ||
          !_foreground ||
          _speechOwnsAudio ||
          processingVoiceCommand) {
        return;
      }
      unawaited(
        _wake.start(
          onDetected: () => activateVoiceCommand(fromWake: true),
          onError: (error) {
            debugPrint('OWW ERROR code=activation_unavailable');
            _beta.count('wake_errors');
            _beta.error(
              'oww',
              _wake.retryableError ? 'audio_failed' : 'init_failed',
            );
            if (_wake.retryableError &&
                _wakeRetries < 3 &&
                _foreground &&
                mounted) {
              final delay = [1, 2, 5][_wakeRetries++];
              _wakeRetry?.cancel();
              _wakeRetry = Timer(Duration(seconds: delay), _resumeWake);
            }
          },
        ),
      );
    });
  }

  final SafetyTtsService _safetyTts = SafetyTtsService();
  late final VlmService _vlm = VlmService(
    backend: HttpVlmBackend.configured(() => AppConfig.vlmBaseUrl),
    capture: _captureVlmFrame,
    speak: (text, owner, isCurrent) =>
        _safetyTts.speakMessage(text, owner: owner, isCurrent: isCurrent),
    cancelSpeech: _safetyTts.cancelMessage,
  );
  Completer<VlmFrame>? _vlmFrameRequest;
  CameraImage? _latestVlmFrame;
  DateTime? _latestVlmFrameAt, _vlmRequestedAt;
  int _vlmCaptureEpoch = 0;
  String _vlmCameraMessage = '';

  // Legacy manual Vosk actions remain opt-in after earlier live false positives.
  // Wake-gated sessions use their own feature flag and the same strict router.
  static const _voiceActionsAccepted = bool.fromEnvironment(
    'VOSK_ACTIONS_ENABLED',
    defaultValue: false,
  );
  final VoskService _vosk = VoskService();
  final VoiceCommandRouter _voiceRouter = VoiceCommandRouter();
  late final VoiceCommandHandler _commandHandler = VoiceCommandHandler(
    start: () async {
      if (!running) await startDetection();
      return running;
    },
    stop: () async {
      if (running) await stopDetection();
    },
    scene: LocalSceneDescription(_describeDetectedObjects),
    previousMessage: () => _safetyTts.lastSpokenText,
    setWarnings: (enabled) {
      _safetyTts.setEnabled(enabled);
      if (mounted) setState(() => voiceEnabled = enabled);
    },
  );

  bool voiceListening = false;
  bool processingVoiceCommand = false;

  String recognizedVoiceText = 'Нажмите микрофон и скажите команду';

  String lastVoiceReply = '';
  Map<String, dynamic>? lastVoiceAction;

  // ======================================
  // DETECTION STATE
  // ======================================

  bool running = false;
  bool waitingForResponse = false;
  bool stopping = false;
  bool starting = false;

  bool voiceEnabled = true;
  double cameraToResultMs = 0;
  bool depthEnabled = false;

  String status = 'Подготовка камеры';
  String lastSafetyWarning = '';

  List<dynamic> detections = [];

  int imageWidth = 0;
  int imageHeight = 0;

  double processingMs = 0;
  double yoloMs = 0;
  double depthMs = 0;
  double fps = 0;

  DateTime lastSent = DateTime.fromMillisecondsSinceEpoch(0);

  DateTime? lastResult;

  static const int frameIntervalMs = 100;

  String get serverUrl => AppConfig.wsDetectUrl;

  String get serverDebugAddress {
    try {
      return serverUrl;
    } catch (error) {
      return 'AppConfig не загружен: $error';
    }
  }

  // ======================================
  // INITIALIZATION
  // ======================================

  @override
  void initState() {
    super.initState();

    WidgetsBinding.instance.addObserver(this);
    _performance.start();
    unawaited(
      BetaPlatform()
          .metadata()
          .then((data) {
            if (mounted) _beta.configure(data);
          })
          .catchError((Object _) {}),
    );
    _beta.status('mode', 'stopped');
    _wake.onActivation = _beta.wakeDetected;
    _wake.onSignalMeasured = (peak, rms) {
      _beta.metric('oww_score_peak', peak);
      _beta.metric('microphone_rms', rms);
    };
    _wake.onChanged = () {
      if (!mounted) return;
      _beta.status(
        'oww',
        _wake.lastError != null
            ? 'error'
            : _wake.isListening
            ? 'listening'
            : !_foreground || _speechOwnsAudio
            ? 'idle'
            : processingVoiceCommand
            ? 'handoff'
            : 'loading',
      );
      setState(() {});
    };
    _wake.onInferenceMeasured = (ms) {
      _performance.record('oww_inference_ms', ms);
      _beta.metric('oww_inference_ms', ms);
    };
    if (_wakeEnabled) {
      unawaited(
        _vosk.initialize().then((_) => _resumeWake()).catchError((
          Object error,
        ) {
          debugPrint('OWW VOSK INIT: $error');
        }),
      );
    }
    _vlm.onChanged = () {
      if (mounted) setState(() {});
    };
    _vosk.onStateChanged = (state) {
      if (!mounted) return;
      _beta.status('vosk', state.name);
      if (state == VoskState.error) _beta.error('vosk', 'recognition_failed');
      setState(() => voiceListening = state == VoskState.listening);
    };
    _vosk.onPartial = (text) {
      if (mounted) setState(() => recognizedVoiceText = 'Слышу речь…');
    };
    _vosk.onMeasured = (metrics) {
      _beta.metric('vosk_load_ms', _vosk.loadMs);
      _beta.metric('vosk_audio_ms', (metrics['audio_ms'] as num?)?.toDouble());
      _beta.metric(
        'vosk_after_speech_ms',
        (metrics['after_speech_ms'] as num?)?.toDouble(),
      );
      _beta.metric(
        'vosk_compute_ms',
        (metrics['native_compute_ms'] as num?)?.toDouble(),
      );
      _performance.record(
        'vosk_recording_ms',
        (metrics['audio_ms'] as num?)?.toDouble(),
      );
      _performance.record(
        'vosk_after_speech_ms',
        (metrics['after_speech_ms'] as num?)?.toDouble(),
      );
      _performance.record(
        'vosk_compute_ms',
        (metrics['native_compute_ms'] as num?)?.toDouble(),
      );
    };
    if (_voiceActionsAccepted) {
      unawaited(
        _vosk.initialize().catchError((Object error) {
          if (mounted) setState(() => recognizedVoiceText = 'Vosk: $error');
        }),
      );
    }
    AndroidCameraCameraX.analysisWidth = const int.fromEnvironment(
      'YOLO_ANALYSIS_WIDTH',
    );
    AndroidCameraCameraX.analysisHeight = const int.fromEnvironment(
      'YOLO_ANALYSIS_HEIGHT',
    );
    AndroidCameraCameraX.frameAdmission = _admitCameraFrame;
    AndroidCameraCameraX.frameProfile = kReleaseMode
        ? null
        : (metrics) {
            for (final metric in metrics.entries) {
              _performance.record(metric.key, metric.value.toDouble());
            }
          };
    _safetyTts.onSpeechStarted = (response, obstacle) {
      _beta.metric('tts_native_start_ms', response);
      _performance.record('tts_response_ms', response);
      _performance.record('confirmed_to_speech_ms', obstacle);
    };
    _safetyTts.onSpeakingChanged = (speaking) async {
      if (speaking && _safetyTts.isWarning) {
        _beta.interruptTrial('safety_warning');
      }
      _beta.status(
        'tts',
        speaking
            ? 'speaking'
            : _safetyTts.offlineVoiceReady
            ? 'ready'
            : 'unavailable',
      );
      _speechOwnsAudio = speaking;
      if (speaking) _voiceRouter.cancel();
      final release = Stopwatch()..start();
      if (speaking && _wakeEnabled) await _wake.stop();
      await _vosk.setSpeaking(speaking);
      if (speaking) {
        _performance.record(
          'microphone_release_ms',
          release.elapsedMicroseconds / 1000,
        );
      }
      if (mounted) setState(() => voiceListening = false);
      if (!speaking) _resumeWake();
    };
    _safetyTts.onLatencyMeasured = (metrics) {
      for (final entry in metrics.entries) {
        _performance.record(entry.key, entry.value);
        _beta.metric(entry.key, entry.value);
      }
    };
    _safetyTts.onMessageStarted = (owner, metrics) {
      _vlm.recordSpeechStart(owner, metrics);
      if (processingVoiceCommand) _beta.speechStarted();
    };
    // Informational narration can wait for a short voice operation. Warnings
    // and critical alerts always remain eligible and cancel microphone work.
    _safetyTts.deferAlert = (priority) =>
        priority == 1 &&
        (_vosk.isListening ||
            _vosk.isProcessing ||
            _vosk.state == VoskState.processing);

    initializeCamera();
    // Paint the first UI before asset loading; all native initialization and
    // warm-up run in the persistent YOLO worker, alongside camera setup.
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) unawaited(_preloadLocalYolo());
    });

    unawaited(
      _safetyTts.initialize().then<void>(
        (_) {
          if (mounted) {
            _beta.status('tts', 'ready');
            setState(() {});
          }
        },
        onError: (Object error) {
          if (mounted) {
            _beta.status('tts', 'unavailable');
            _beta.error('tts', 'init_failed');
          }
          debugPrint('TTS initialization error: $error');
          if (mounted) setState(() {});
        },
      ),
    );
  }

  Future<void> _preloadLocalYolo() async {
    _beta.status('yolo', 'loading');
    try {
      await _localYolo.initialize();
      if (mounted) {
        _beta.status('yolo', 'ready');
        setState(() => _offlineModelStatus = 'готова');
      }
    } catch (error) {
      debugPrint('OFFLINE PRELOAD ERROR: $error');
      if (mounted) {
        _beta.status('yolo', 'unavailable');
        _beta.error('yolo', 'init_failed');
        setState(() => _offlineModelStatus = 'недоступна');
      }
    }
  }

  void _logFirstDetectionResult(String mode) {
    if (!_awaitingFirstResult) return;
    _awaitingFirstResult = false;
    _performance.record(
      'detect_startup_ms',
      _detectStartup!.elapsedMicroseconds / 1000,
    );
    debugPrint(
      'DETECT PERF mode=$mode detect_startup_ms='
      '${(_detectStartup!.elapsedMicroseconds / 1000).toStringAsFixed(2)}',
    );
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    _foreground = state == AppLifecycleState.resumed;
    if (!_foreground) {
      _beta.interruptTrial('background');
      _voiceRouter.cancel();
      unawaited(_vosk.cancel());
      voiceListening = false;
      _wakeResume?.cancel();
      _wakeRetry?.cancel();
      if (_wakeEnabled) unawaited(_wake.stop());
    }
    if (state != AppLifecycleState.resumed) cancelEnvironmentDescription();
    if (state == AppLifecycleState.resumed) {
      _wakeRetries = 0;
      _safetyTts.setEnabled(voiceEnabled);
      _resumeWake();
    } else if (state == AppLifecycleState.paused ||
        state == AppLifecycleState.detached) {
      _safetyTts.setEnabled(false);

      unawaited(_safetyTts.stop());
    }
  }

  // ======================================
  // CAMERA INITIALIZATION
  // ======================================

  Future<void> initializeCamera() => _cameraInitialization ??=
      _initializeCamera().whenComplete(() => _cameraInitialization = null);

  Future<void> _initializeCamera() async {
    try {
      final cameras = await availableCameras();

      if (cameras.isEmpty) {
        throw StateError('Камеры не найдены');
      }

      final selected = cameras.firstWhere(
        (camera) => camera.lensDirection == CameraLensDirection.back,
        orElse: () => cameras.first,
      );

      final camera = CameraController(
        selected,
        ResolutionPreset.high,
        enableAudio: false,
        imageFormatGroup: ImageFormatGroup.nv21,
      );

      await camera.initialize();

      await camera.lockCaptureOrientation(DeviceOrientation.portraitUp);

      if (!mounted) {
        await camera.dispose();
        return;
      }

      setState(() {
        controller = camera;
        status = 'Камера готова';
      });
    } catch (error) {
      if (mounted) {
        setState(() {
          status = 'Ошибка камеры. Проверьте разрешение и повторите запуск.';
        });
      }
    }
  }

  // ======================================
  // START DETECTION
  // ======================================

  Future<void> startDetection() async {
    if (running || stopping || starting || !mounted) return;
    if (controller?.value.isInitialized != true) await initializeCamera();
    if (!mounted) return;
    final camera = controller;
    if (running ||
        stopping ||
        starting ||
        camera == null ||
        !camera.value.isInitialized) {
      return;
    }

    starting = true;
    _vlmCameraMessage = '';
    _safetyTts.resetScene();
    final session = ++_session;
    _detectStartup = Stopwatch()..start();
    _awaitingFirstResult = true;
    final wasPreloaded = _localYolo.isReady;
    setState(
      () => status = wasPreloaded
          ? 'Запускаю обнаружение…'
          : 'Подготовка автономного обнаружения…',
    );
    try {
      try {
        await _localYolo.initialize();
      } catch (error) {
        // Online remains available if the local asset/native runtime fails.
        debugPrint('Local YOLO unavailable at Start: $error');
        if (_offlineOnly) rethrow;
        final channel = await _modeManager.tryConnect(serverUrl);
        if (!mounted || session != _session) {
          unawaited(channel?.sink.close());
          return;
        }
        if (channel == null) rethrow;
        try {
          await _encoder.start();
        } catch (_) {
          unawaited(channel.sink.close());
          rethrow;
        }
        if (!mounted || session != _session) {
          unawaited(channel.sink.close());
          return;
        }
        _attachConnectedSocket(channel);
      }
      if (!mounted || (!_modeManager.isConnected && session != _session)) {
        return;
      }
      if (!_modeManager.isConnected) _modeManager.setOffline();
      _offlineModelStatus = _localYolo.isReady ? 'готова' : 'недоступна';
      running = true;
      waitingForResponse = false;
      _localYolo.beginSession();
      lastResult = null;
      lastSent = DateTime.fromMillisecondsSinceEpoch(0);

      await camera.startImageStream(processFrame);
      if (!mounted || !running) return;
      debugPrint(
        'DETECT PERF detect_stream_start_ms='
        '${(_detectStartup!.elapsedMicroseconds / 1000).toStringAsFixed(2)} '
        'preloaded=$wasPreloaded mode=${_modeManager.mode.name}',
      );
      if (_modeManager.isOffline) {
        _startReconnectTimer();
        // Server negotiation runs in parallel with working local detection.
        if (!_offlineOnly) unawaited(_reconnectIfPossible());
      }
      setState(() {
        status = _modeManager.isConnected
            ? 'Подключено: обнаружение и глубина'
            : 'Автономный режим: обнаружение и голос, расстояние недоступно';
      });
    } catch (error) {
      await stopDetection(
        errorMessage: 'Обнаружение недоступно. Повторите запуск.',
      );
      if (voiceEnabled && mounted) {
        await _safetyTts.speakMessage('Внимание. Обнаружение недоступно.');
      }
    } finally {
      starting = false;
      if (mounted) setState(() {});
    }
  }

  void _attachConnectedSocket(WebSocketChannel channel) {
    _reconnectTimer?.cancel();
    ++_session;
    _safetyTts.resetScene();
    _localYolo.cancelPending();
    waitingForResponse = false;
    lastResult = null;
    _modeManager.setConnected();
    socket = channel;
    subscription = channel.stream.listen(
      (message) {
        if (identical(socket, channel)) onResult(message);
      },
      onError: (Object error) {
        if (identical(socket, channel)) {
          unawaited(_switchToOffline('Ошибка соединения'));
        }
      },
      onDone: () {
        if (identical(socket, channel)) {
          unawaited(_switchToOffline('Сервер отключён'));
        }
      },
    );
  }

  void _startReconnectTimer() {
    _reconnectTimer?.cancel();
    if (_offlineOnly) return;
    _reconnectTimer = Timer.periodic(
      const Duration(seconds: 15),
      (_) => unawaited(_reconnectIfPossible()),
    );
  }

  Future<void> _reconnectIfPossible() async {
    if (_reconnecting ||
        !running ||
        stopping ||
        !_modeManager.isOffline ||
        _offlineOnly) {
      return;
    }
    _reconnecting = true;
    final session = _session;
    try {
      final channel = await _modeManager.tryConnect(serverUrl);
      if (channel == null) return;
      try {
        await _encoder.start();
      } catch (_) {
        unawaited(channel.sink.close());
        rethrow;
      }
      if (!mounted ||
          !running ||
          session != _session ||
          !_modeManager.isOffline ||
          stopping) {
        unawaited(channel.sink.close());
        return;
      }
      _attachConnectedSocket(channel);
      responseTimeout?.cancel();
      waitingForResponse = false;
      lastSent = DateTime.fromMillisecondsSinceEpoch(0);
      setState(() {
        detections = [];
        imageWidth = 0;
        imageHeight = 0;
        depthEnabled = false;
        status = 'Подключение к серверу восстановлено';
        lastSafetyWarning = '';
      });
    } catch (error) {
      debugPrint('Server reconnect error: $error');
    } finally {
      _reconnecting = false;
    }
  }

  Future<void> _switchToOffline(String reason) async {
    if (!running || stopping || !_modeManager.isConnected) return;
    _modeManager.setUnavailable();
    final session = ++_session;
    _safetyTts.resetScene();
    _localYolo.cancelPending();
    responseTimeout?.cancel();
    responseTimeout = null;
    waitingForResponse = false;

    final previousSubscription = subscription;
    final previousSocket = socket;
    subscription = null;
    socket = null;
    await previousSubscription?.cancel();
    try {
      await previousSocket?.sink.close().timeout(
        const Duration(milliseconds: 600),
      );
    } catch (_) {}

    if (!mounted || !running || stopping || session != _session) return;
    setState(() => status = 'Переключение в автономный режим: $reason');
    try {
      await _localYolo.initialize();
      if (!mounted || !running || stopping || session != _session) return;
      _modeManager.setOffline();
      _localYolo.beginSession();
      _startReconnectTimer();
      setState(() {
        detections = [];
        imageWidth = 0;
        imageHeight = 0;
        depthEnabled = false;
        depthMs = 0;
        processingMs = 0;
        yoloMs = 0;
        offlinePreprocessMs = 0;
        offlinePostprocessMs = 0;
        lastSafetyWarning = '';
        status = 'Автономный режим: обнаружение и голос, расстояние недоступно';
      });
      if (voiceEnabled && mounted) {
        unawaited(
          _safetyTts.speakMessage(
            'Сервер недоступен. Включено локальное обнаружение без измерения расстояния.',
          ),
        );
      }
    } catch (error) {
      await stopDetection(
        errorMessage: 'Обнаружение недоступно. Повторите запуск.',
      );
      if (voiceEnabled && mounted) {
        await _safetyTts.speakMessage('Внимание. Обнаружение недоступно.');
      }
    }
  }

  // ======================================
  // FRAME PROCESSING
  // ======================================

  bool _admitCameraFrame() {
    // Count all analyzer callbacks, including those dropped before plane transfer.
    _performance.cameraFrame();
    if (!const bool.fromEnvironment('CAMERA_EARLY_DROP', defaultValue: true)) {
      return true;
    }
    return running &&
        !stopping &&
        (!_modeManager.isOffline ||
            (!waitingForResponse && !_localYolo.isBusy));
  }

  void processFrame(CameraImage frame) {
    _latestVlmFrame = frame;
    _latestVlmFrameAt = DateTime.now().toUtc();
    _offerVlmFrame(
      frame,
    ); // One requested frame; never await VLM from the detection pipeline.
    if (defaultTargetPlatform != TargetPlatform.android) {
      _performance.cameraFrame();
    }
    if (!running || waitingForResponse || stopping) {
      return;
    }

    // Drop frames before copying NV21/JPEG. Cancellation never opens the
    // native slot until the actual old reply has drained.
    if (_modeManager.isOffline && _localYolo.isBusy) return;
    if (_modeManager.isConnected && _encoder.isBusy) return;
    final now = DateTime.now();

    final interval = _modeManager.isOffline
        ? _offlineFrameIntervalMs
        : frameIntervalMs;
    if (now.difference(lastSent).inMilliseconds < interval) return;

    waitingForResponse = true;
    lastSent = now;

    final sensorOrientation = controller?.description.sensorOrientation ?? 90;

    final rotation = frame.width > frame.height
        ? ((sensorOrientation % 360) + 360) % 360
        : 0;

    if (_modeManager.isOffline) {
      unawaited(_processOfflineFrame(frame, rotation));
    } else if (_modeManager.isConnected) {
      unawaited(_sendFrame(frame, rotation));
    } else {
      waitingForResponse = false;
    }
  }

  Future<void> _processOfflineFrame(CameraImage frame, int rotation) async {
    final session = _session;
    final receivedAt = DateTime.now();
    try {
      // Connected Mode continues using the original JPEG/WebSocket encoder.
      // Offline Mode reads NV21 directly and avoids the JPEG round-trip.
      final result = await _localYolo.detectNv21(frame, rotation);
      if (!mounted ||
          !running ||
          session != _session ||
          !_modeManager.isOffline ||
          stopping) {
        return;
      }
      cameraToResultMs =
          DateTime.now().difference(receivedAt).inMicroseconds / 1000;
      _beta.status('mode', 'offline');
      _beta.status('yolo', 'ready');
      _beta.metric('camera_to_yolo_ms', cameraToResultMs);
      _beta.metric('yolo_inference_ms', result.yoloMs);
      _logFirstDetectionResult('offline');
      final alerts = _safetyTts.onDetections(
        detections: result.detections,
        imageWidth: result.imageWidth,
        imageHeight: result.imageHeight,
        frameAgeMs: DateTime.now().difference(receivedAt).inMicroseconds / 1000,
      );
      _performance.record('camera_to_result_ms', cameraToResultMs);
      _performance.record('inference_ms', result.yoloMs);
      _performance.record('preprocess_ms', result.preprocessMs);
      _performance.record('transfer_copy_ms', result.transferMs);
      _performance.record('materialize_ms', result.materializeMs);
      _performance.record('input_tensor_copy_ms', result.inputCopyMs);
      _performance.record('output_view_ms', result.outputReadMs);
      _performance.record('postprocess_ms', result.postprocessMs);
      _performance.record(
        'isolate_roundtrip_overhead_ms',
        result.processingMs - result.workerMs - result.transferMs,
      );
      _performance.record('safety_ms', _safetyTts.lastSafetyMs);
      _performance.yoloResult();
      final now = DateTime.now();
      final elapsed = lastResult == null
          ? _detectStartup?.elapsedMicroseconds ?? 0
          : now.difference(lastResult!).inMicroseconds;
      lastResult = now;
      setState(() {
        detections = result.detections;
        imageWidth = result.imageWidth;
        imageHeight = result.imageHeight;
        processingMs = result.processingMs;
        yoloMs = result.yoloMs;
        offlinePreprocessMs = result.preprocessMs;
        offlinePostprocessMs = result.postprocessMs;
        depthMs = 0;
        depthEnabled = false;
        fps = elapsed > 0 ? 1000000 / elapsed : 0;
        lastSafetyWarning = alerts.isEmpty ? '' : alerts.first.text;
      });
    } catch (error) {
      if (error is YoloRequestCancelled || session != _session) return;
      debugPrint('OFFLINE YOLO ERROR: $error');
      if (running && _modeManager.isOffline && !stopping) {
        await stopDetection(
          errorMessage: 'Обнаружение недоступно: ошибка локальной модели',
        );
        if (voiceEnabled && mounted) {
          await _safetyTts.speakMessage('Ошибка локального обнаружения.');
        }
      }
    } finally {
      if (session == _session && _modeManager.isOffline) {
        waitingForResponse = false;
      }
    }
  }

  Future<void> _sendFrame(CameraImage frame, int rotation) async {
    final session = _session;
    try {
      final jpeg = await _encoder.encode(frame, rotation);

      if (session != _session) return;
      if (!running || !_modeManager.isConnected || socket == null) {
        waitingForResponse = false;
        return;
      }

      socket!.sink.add(jpeg);

      responseTimeout?.cancel();

      responseTimeout = Timer(const Duration(seconds: 10), () {
        if (running) {
          unawaited(_switchToOffline('Сервер не ответил вовремя'));
        }
      });
    } catch (error) {
      if (session != _session) return;
      debugPrint('Frame processing error: $error');
      waitingForResponse = false;
      if (running && _modeManager.isConnected && !stopping) {
        unawaited(_switchToOffline('Ошибка обработки кадра'));
      }
    }
  }

  // ======================================
  // SERVER RESPONSE
  // ======================================

  void onResult(dynamic message) {
    if (!mounted || !running || !_modeManager.isConnected) return;

    try {
      final data = jsonDecode(message as String) as Map<String, dynamic>;

      if (!data.containsKey('detections')) return;
      _logFirstDetectionResult('connected');

      responseTimeout?.cancel();
      responseTimeout = null;

      final frameDetections = data['detections'] as List<dynamic>? ?? [];
      final frameWidth = (data['image_width'] as num?)?.toInt() ?? 0;
      final frameHeight = (data['image_height'] as num?)?.toInt() ?? 0;
      // Same visual policy and same speaker in both modes. Do not forward
      // arbitrary server prose or experimental distance_m values to speech.
      final alerts = _safetyTts.onDetections(
        detections: frameDetections,
        imageWidth: frameWidth,
        imageHeight: frameHeight,
        allowReliableDepth: data['depth_enabled'] == true,
        frameAgeMs: DateTime.now().difference(lastSent).inMicroseconds / 1000,
      );
      _performance.yoloResult();
      final roundTrip =
          DateTime.now().difference(lastSent).inMicroseconds / 1000;
      _beta.status('mode', 'connected');
      _beta.metric('camera_to_yolo_ms', roundTrip);
      _performance.record('camera_to_result_ms', roundTrip);
      _performance.record(
        'server_yolo_ms',
        (data['yolo_ms'] as num?)?.toDouble(),
      );
      _performance.record(
        'server_depth_ms',
        (data['depth_ms'] as num?)?.toDouble(),
      );
      final backendMs = (data['processing_ms'] as num?)?.toDouble();
      _performance.record('server_processing_ms', backendMs);
      if (backendMs != null) {
        _performance.record('network_and_encoding_ms', roundTrip - backendMs);
      }
      _performance.record('safety_ms', _safetyTts.lastSafetyMs);
      final currentWarning = alerts.isEmpty ? '' : alerts.first.text;

      final now = DateTime.now();
      var currentFps = 0.0;

      if (lastResult != null) {
        final elapsed = now.difference(lastResult!).inMicroseconds;

        if (elapsed > 0) {
          currentFps = 1000000 / elapsed;
        }
      }

      lastResult = now;

      setState(() {
        detections = frameDetections;

        lastSafetyWarning = currentWarning;

        imageWidth = frameWidth;

        imageHeight = frameHeight;

        processingMs = (data['processing_ms'] as num?)?.toDouble() ?? 0;

        yoloMs = (data['yolo_ms'] as num?)?.toDouble() ?? 0;

        depthMs = (data['depth_ms'] as num?)?.toDouble() ?? 0;

        depthEnabled = data['depth_enabled'] == true;

        fps = currentFps;
      });
    } catch (error) {
      debugPrint('Response error: $error');
    } finally {
      waitingForResponse = false;
    }
  }

  // ======================================
  // VOICE COMMAND PROCESSING
  // ======================================

  Future<void> _executeVoiceCommand(VoiceCommand command) async {
    try {
      final reply = await _commandHandler.handleCommand(command);
      if (!mounted) return;
      if (command != VoiceCommand.repeat) {
        lastVoiceReply = reply;
      }
      await _safetyTts.speakMessage(
        reply,
        remember: command != VoiceCommand.repeat,
      );
    } catch (error) {
      debugPrint('Voice command failed: $error');

      if (mounted) {
        await _safetyTts.speakMessage('Ошибка выполнения команды');
      }
    }
  }

  // ======================================
  // OBJECT DESCRIPTION
  // ======================================

  String _describeDetectedObjects() {
    if (!running) {
      return 'Нет свежих данных с камеры';
    }

    final resultAt = lastResult;
    final age = resultAt == null ? null : DateTime.now().difference(resultAt);
    if (age == null || age.isNegative || age > SafetyService.maxFrameGap) {
      return 'Нет свежих данных с камеры';
    }

    return _safetyTts.describeScene();
  }

  // ======================================
  // STOP DETECTION
  // ======================================

  Future<void> stopDetection({String? errorMessage}) async {
    _beta.status('mode', 'stopped');
    cancelEnvironmentDescription();
    if (stopping) return;

    stopping = true;
    ++_session;
    _awaitingFirstResult = false;
    _localYolo.cancelPending();
    _reconnectTimer?.cancel();
    _modeManager.setUnavailable();
    running = false;
    waitingForResponse = false;

    responseTimeout?.cancel();
    responseTimeout = null;

    await _safetyTts.stop();

    try {
      await subscription?.cancel();
      subscription = null;

      final camera = controller;

      if (camera != null && camera.value.isStreamingImages) {
        await camera.stopImageStream();
      }

      await socket?.sink.close().timeout(const Duration(milliseconds: 600));
      socket = null;
    } catch (error) {
      debugPrint('Stop error: $error');
    } finally {
      stopping = false;

      if (mounted) {
        setState(() {
          detections = [];
          lastSafetyWarning = '';

          imageWidth = 0;
          imageHeight = 0;

          processingMs = 0;
          yoloMs = 0;
          offlinePreprocessMs = 0;
          offlinePostprocessMs = 0;
          depthMs = 0;
          fps = 0;

          depthEnabled = false;
          status = errorMessage ?? 'Обнаружение остановлено';
        });
      }
    }
  }

  // ======================================
  // CAMERA PREVIEW
  // ======================================

  Widget buildCameraPreview() {
    final camera = controller;

    if (camera == null || !camera.value.isInitialized) {
      if (status.startsWith('Ошибка камеры')) {
        return Center(child: Text(status, textAlign: TextAlign.center));
      }

      return const Center(child: CircularProgressIndicator());
    }

    return Container(
      color: Colors.black,
      alignment: Alignment.center,
      child: Semantics(
        image: true,
        label: 'Изображение с камеры',
        excludeSemantics: true,
        child: CameraPreview(
          camera,
          child: CustomPaint(
            painter: LiveDetectionPainter(
              detections: detections,
              imageWidth: imageWidth,
              imageHeight: imageHeight,
            ),
          ),
        ),
      ),
    );
  }

  // ======================================
  // PUSH-TO-TALK VOICE INPUT
  // ======================================

  Future<VlmFrame> _captureVlmFrame() async {
    _vlmRequestedAt = DateTime.now().toUtc();
    final token = ++_vlmCaptureEpoch;
    await _encoder.start();
    if (!mounted ||
        !running ||
        token != _vlmCaptureEpoch ||
        controller?.value.isStreamingImages != true) {
      throw StateError('Camera is not streaming');
    }
    final request = Completer<VlmFrame>();
    _vlmFrameRequest = request;
    final latest = _latestVlmFrame;
    final captured = _latestVlmFrameAt;
    if (latest != null &&
        captured != null &&
        DateTime.now().toUtc().difference(captured) <
            const Duration(milliseconds: 250)) {
      _offerVlmFrame(latest, capturedAt: captured);
    }
    try {
      return await request.future.timeout(const Duration(seconds: 2));
    } finally {
      if (identical(_vlmFrameRequest, request)) _vlmFrameRequest = null;
    }
  }

  void _offerVlmFrame(CameraImage frame, {DateTime? capturedAt}) {
    final request = _vlmFrameRequest;
    if (request == null || request.isCompleted || !running || _encoder.isBusy) {
      return;
    }
    _vlmFrameRequest = null;
    capturedAt ??= DateTime.now().toUtc();
    final acquisitionMs = _vlmRequestedAt == null
        ? 0.0
        : DateTime.now().toUtc().difference(_vlmRequestedAt!).inMicroseconds /
              1000;
    final sensor = controller?.description.sensorOrientation ?? 90;
    final rotation = frame.width > frame.height
        ? (sensor % 360 + 360) % 360
        : 0;
    final watch = Stopwatch()..start();
    unawaited(
      _encoder
          .encode(frame, rotation, maxDimension: 640)
          .then(
            (jpeg) {
              if (!request.isCompleted) {
                request.complete(
                  VlmFrame(
                    jpeg,
                    capturedAt!,
                    acquisitionMs: acquisitionMs,
                    preprocessingMs: watch.elapsedMicroseconds / 1000,
                  ),
                );
              }
            },
            onError: (Object error, StackTrace stack) {
              if (!request.isCompleted) request.completeError(error, stack);
            },
          ),
    );
  }

  Future<String?> describeEnvironment() async {
    if (!mounted) return null;
    if (!running || controller?.value.isStreamingImages != true) {
      const message = 'Сначала нажмите «Начать обнаружение»';
      setState(() => _vlmCameraMessage = message);
      await _safetyTts.speakMessage(message);
      return null;
    }
    if (_vlm.isBusy) return null;
    setState(() => _vlmCameraMessage = '');
    await _safetyTts.speakMessage('Запрашиваю подробное описание на сервере');
    if (!mounted || !_foreground || !running) return null;
    return _vlm.describe();
  }

  void cancelEnvironmentDescription() {
    _latestVlmFrame = null;
    _latestVlmFrameAt = null;
    ++_vlmCaptureEpoch;
    _vlm.cancel();
    final pending = _vlmFrameRequest;
    _vlmFrameRequest = null;
    if (pending != null && !pending.isCompleted) {
      pending.completeError(StateError('VLM cancelled'));
    }
  }

  VlmService get diagnosticVlm {
    if (kReleaseMode &&
        !const bool.fromEnvironment('VLM_DIAGNOSTICS_ENABLED')) {
      throw StateError('Explicit VLM diagnostics build required');
    }
    return _vlm;
  }

  WakeWordService get diagnosticWake {
    if (kReleaseMode &&
        !const bool.fromEnvironment('OWW_DIAGNOSTICS_ENABLED')) {
      throw StateError('Explicit OWW diagnostics build required');
    }
    return _wake;
  }

  Future<void> setWakeListeningForDiagnostics(bool enabled) async {
    if (kReleaseMode &&
        !const bool.fromEnvironment('OWW_DIAGNOSTICS_ENABLED')) {
      throw StateError('Explicit OWW diagnostics build required');
    }
    _wakeDiagnosticsSuspended = !enabled;
    _wakeResume?.cancel();
    if (enabled) {
      _resumeWake();
    } else {
      await _wake.stop();
    }
  }

  SafetyTtsService get diagnosticSpeech {
    if (kReleaseMode &&
        !const bool.fromEnvironment('VLM_DIAGNOSTICS_ENABLED')) {
      throw StateError('Explicit VLM diagnostics build required');
    }
    return _safetyTts;
  }

  Future<void> suspendCameraForDiagnostic() async {
    if (kReleaseMode &&
        !const bool.fromEnvironment('VOSK_DIAGNOSTICS_ENABLED')) {
      throw StateError('Explicit diagnostics build required');
    }
    await stopDetection();
    await _cameraInitialization;
    final camera = controller;
    controller = null;
    await camera?.dispose();
    if (mounted) setState(() {});
  }

  VoskService get diagnosticVosk {
    if (kReleaseMode &&
        !const bool.fromEnvironment('VOSK_DIAGNOSTICS_ENABLED')) {
      throw StateError('Explicit diagnostics build required');
    }
    return _vosk;
  }

  Future<void> activateVoiceCommand({bool fromWake = false}) async {
    if (!mounted || _speechOwnsAudio) return;
    if (_vosk.isListening) {
      await _vosk.stopListening();
      return;
    }
    if (processingVoiceCommand) {
      _voiceRouter.cancel();
      await _vosk.cancel();
      return;
    }
    setState(() => processingVoiceCommand = true);
    int? id;
    try {
      final pending = _vosk.startListening();
      id = _vosk.session;
      _voiceRouter.begin(id);
      final text = await pending;
      if (mounted && !_speechOwnsAudio && text == null && _vosk.isCurrent(id)) {
        _beta.count('no_command');
        _beta.error('vosk', 'no_command');
        if (fromWake) {
          await _safetyTts.speakMessage(
            'Команда не распознана. Повторите после «Эй, Нави».',
          );
        }
        return;
      }
      if (!mounted ||
          _speechOwnsAudio ||
          text == null ||
          !_vosk.isCurrent(id)) {
        return;
      }
      final command = _voiceRouter.route(
        text,
        session: id,
        isFinal: true,
        alternatives: _vosk.alternatives,
      );
      debugPrint(
        'VOSK ROUTE session=$id command=${command.name} camera_active=$running',
      );
      _beta.recognized(command);
      if (command == VoiceCommand.unknown) {
        if (_voiceRouter.lastRejection == 'primary_unknown') {
          _beta.count('vosk_primary_unknown');
        } else if (_voiceRouter.lastRejection == 'alternatives_conflict') {
          _beta.count('vosk_alternatives_conflict');
          if (_voiceRouter.primaryCandidate == VoiceCommand.describe) {
            _beta.count('vosk_rejected_describe');
          } else if (_voiceRouter.primaryCandidate ==
              VoiceCommand.describeEnvironment) {
            _beta.count('vosk_rejected_describe_environment');
          }
        }
        debugPrint(
          'VOSK REJECT reason=${_voiceRouter.lastRejection} candidate=${_voiceRouter.primaryCandidate.name}',
        );
      }
      setState(() => recognizedVoiceText = betaCommandLabels[command]!);
      final actionsEnabled =
          (_voiceActionsAccepted ||
          (fromWake &&
              _wakeEnabled &&
              const bool.fromEnvironment(
                'OWW_ACTIONS_ENABLED',
                defaultValue: true,
              )));
      final execute = actionsEnabled && command != VoiceCommand.unknown;
      if (fromWake && command == VoiceCommand.unknown) {
        await _safetyTts.speakMessage(
          'Команда не распознана. Повторите попытку.',
        );
      }
      if (execute) {
        if (!_vosk.beginExecution(id)) return;
        if (command == VoiceCommand.describeEnvironment) {
          await describeEnvironment();
        } else {
          await _executeVoiceCommand(command);
        }
      }
      lastVoiceAction = {
        'session': id,
        'command': command.name,
        'raw_text': text,
        'running_after': running,
        'reply': lastVoiceReply,
        'actions_enabled': actionsEnabled,
        'wake_gated': fromWake,
        'executed': execute,
        'intent_only': !execute && command == VoiceCommand.describeEnvironment,
      };
      if (const bool.fromEnvironment('VOSK_DIAGNOSTICS_ENABLED')) {
        unawaited(
          NativeVoskBackend.channel
              .invokeMethod<void>('logAction', {
                'diagnostic_capture': true,
                'type': 'action',
                'session': id,
                'command': command.name,
                'raw_text': text,
                'running_after': running,
                'reply': lastVoiceReply,
                'actions_enabled': actionsEnabled,
                'wake_gated': fromWake,
                'executed': execute,
                'intent_only':
                    !execute && command == VoiceCommand.describeEnvironment,
                'wall_time_ms': DateTime.now().millisecondsSinceEpoch,
              })
              .catchError((Object error) {
                debugPrint('Vosk action logging: $error');
              }),
        );
      }
      debugPrint(
        'VOSK ACTION session=$id command=${command.name} running=$running',
      );
    } catch (error) {
      _beta.count('voice_errors');
      _beta.error('vosk', 'recognition_failed');
      debugPrint('VOSK COMMAND ERROR code=recognition_failed');
      if (mounted) {
        setState(
          () => recognizedVoiceText =
              'Не удалось распознать команду. Повторите попытку.',
        );
      }
    } finally {
      _beta.commandFinished();
      if (id != null) _vosk.endExecution(id);
      if (mounted) setState(() => processingVoiceCommand = false);
      _resumeWake();
    }
  }

  BetaDiagnostics get betaDiagnostics => _beta;

  void _openBetaDiagnostics() async {
    try {
      _beta.configure(await BetaPlatform().metadata());
    } catch (_) {}
    if (!mounted) return;
    Navigator.of(context).push(
      MaterialPageRoute<void>(
        builder: (_) => BetaDiagnosticsPage(
          diagnostics: _beta,
          onRetry: () {
            _wakeRetries = 0;
            _resumeWake();
          },
          onInstructionsVisibilityChanged: (visible) async {
            _wakeDiagnosticsSuspended = visible;
            if (visible) {
              _wakeResume?.cancel();
              await _wake.stop();
            } else {
              _resumeWake();
            }
          },
        ),
      ),
    );
  }

  // ======================================
  // USER INTERFACE
  // ======================================

  @override
  Widget build(BuildContext context) {
    final cameraReady = controller?.value.isInitialized == true;

    return Scaffold(
      appBar: AppBar(
        title: const Text('Навигационный помощник'),
        centerTitle: true,
        actions: [
          IconButton(
            tooltip: 'Диагностика беты',
            icon: const Icon(Icons.science_outlined),
            onPressed: _openBetaDiagnostics,
          ),
        ],
      ),
      body: SafeArea(
        child: Column(
          children: [
            Expanded(child: buildCameraPreview()),

            Flexible(
              flex: 2,
              child: SingleChildScrollView(
                child: Padding(
                  padding: const EdgeInsets.all(16),
                  child: Column(
                    children: [
                      Text('Состояние: $status', textAlign: TextAlign.center),
                      Text('Локальная модель: $_offlineModelStatus'),
                      if (voiceEnabled && !_safetyTts.offlineVoiceReady)
                        Text(
                          _safetyTts.lastError == null
                              ? 'Подготовка голоса…'
                              : 'Голосовые предупреждения недоступны. Проверьте '
                                    'русский офлайн-голос в настройках синтеза речи Android.',
                          textAlign: TextAlign.center,
                          style: const TextStyle(color: Colors.orange),
                        ),

                      Text(
                        _modeManager.isOffline
                            ? 'Автономный режим · Расстояние недоступно'
                            : _modeManager.isConnected
                            ? 'Подключено к серверу'
                            : 'Обнаружение не запущено',
                        textAlign: TextAlign.center,
                        style: TextStyle(
                          fontWeight: FontWeight.bold,
                          color: _modeManager.isOffline ? Colors.orange : null,
                        ),
                      ),

                      Text(
                        'Сервер: $serverDebugAddress',
                        textAlign: TextAlign.center,
                        style: const TextStyle(fontSize: 11),
                      ),

                      const SizedBox(height: 8),

                      Text(
                        'Объектов: ${detections.length} | '
                        'Кадров в секунду: ${fps.toStringAsFixed(1)}',
                      ),

                      const SizedBox(height: 4),

                      Text(
                        _modeManager.isOffline
                            ? 'Локальная обработка: ${processingMs.toStringAsFixed(0)} мс | '
                                  'Подготовка: ${offlinePreprocessMs.toStringAsFixed(0)} мс | '
                                  'YOLO: ${yoloMs.toStringAsFixed(0)} мс | '
                                  'Результат: ${offlinePostprocessMs.toStringAsFixed(0)} мс'
                            : 'Сервер: ${processingMs.toStringAsFixed(0)} мс | '
                                  'YOLO: ${yoloMs.toStringAsFixed(0)} мс | '
                                  'Глубина: ${depthEnabled ? '${depthMs.toStringAsFixed(0)} мс' : 'выключена'}',
                        textAlign: TextAlign.center,
                      ),

                      if (imageWidth > 0 && imageHeight > 0) ...[
                        const SizedBox(height: 4),

                        Text(
                          'Кадр: '
                          '$imageWidth x $imageHeight',
                        ),
                      ],

                      const SizedBox(height: 8),

                      SwitchListTile(
                        contentPadding: EdgeInsets.zero,
                        title: const Text('Только автономное обнаружение'),
                        subtitle: Text(
                          _offlineOnly
                              ? 'Обнаружение работает без сервера. Подробное описание требует Wi-Fi.'
                              : 'Подробное описание снимка доступно по Wi-Fi.',
                        ),
                        value: _offlineOnly,
                        onChanged: running || starting || stopping
                            ? null
                            : (value) => setState(() => _offlineOnly = value),
                      ),

                      SwitchListTile(
                        contentPadding: EdgeInsets.zero,
                        title: const Text('Голосовые предупреждения'),
                        subtitle: const Text(
                          'Предупреждать об обнаруженных объектах',
                        ),
                        secondary: const Icon(Icons.record_voice_over),
                        value: voiceEnabled,
                        onChanged: (value) {
                          _safetyTts.setEnabled(value);

                          setState(() {
                            voiceEnabled = value;
                          });
                        },
                      ),

                      if (lastSafetyWarning.isNotEmpty)
                        Padding(
                          padding: const EdgeInsets.symmetric(vertical: 6),
                          child: Text(
                            lastSafetyWarning,
                            textAlign: TextAlign.center,
                            maxLines: 2,
                            style: const TextStyle(
                              fontSize: 14,
                              fontWeight: FontWeight.w500,
                            ),
                          ),
                        ),

                      const SizedBox(height: 8),

                      Text(
                        _speechOwnsAudio
                            ? 'Озвучивание'
                            : switch (_vosk.state) {
                                VoskState.loadingModel =>
                                  'Подготовка голосового ввода…',
                                VoskState.listening =>
                                  'Слушаю. Нажмите ещё раз для завершения',
                                VoskState.processing =>
                                  'Распознаю команду. Можно отменить',
                                VoskState.commandExecution =>
                                  'Выполняю команду',
                                VoskState.error =>
                                  'Распознавание недоступно. Можно повторить',
                                _ =>
                                  _wakeEnabled
                                      ? 'Голосовые команды: начать, закончить, что впереди, опиши окружение'
                                      : _voiceActionsAccepted
                                      ? 'Нажмите микрофон: начать, закончить, что впереди, опиши окружение'
                                      : 'Голос в режиме проверки. Для управления используйте кнопки.',
                              },
                        textAlign: TextAlign.center,
                        style: const TextStyle(fontWeight: FontWeight.w500),
                      ),

                      const SizedBox(height: 8),

                      if (recognizedVoiceText.isNotEmpty)
                        Padding(
                          padding: const EdgeInsets.symmetric(vertical: 4),
                          child: Text(
                            recognizedVoiceText,
                            maxLines: 3,
                            textAlign: TextAlign.center,
                          ),
                        ),

                      const SizedBox(height: 8),

                      if (_wakeEnabled)
                        Semantics(
                          excludeSemantics: true,
                          label:
                              _wake.lastError ??
                              (_wake.isListening
                                  ? 'Голосовая активация готова. Можно произнести ключевую фразу.'
                                  : 'Подготовка голосовой активации'),
                          child: Text(
                            _wake.lastError ??
                                (_wake.isListening
                                    ? 'Скажите «Эй, Нави», затем команду'
                                    : 'Подготовка активации голосом…'),
                            textAlign: TextAlign.center,
                          ),
                        ),

                      OutlinedButton.icon(
                        onPressed: () => activateVoiceCommand(fromWake: false),
                        icon: const Icon(Icons.mic),
                        label: Text(
                          processingVoiceCommand
                              ? 'Завершить / отменить'
                              : _voiceActionsAccepted
                              ? 'Голосовая команда'
                              : 'Проверить голос (без действий)',
                        ),
                      ),

                      if (_vlm.statusText.isNotEmpty)
                        Semantics(
                          liveRegion:
                              _vlm.state == VlmState.capturing ||
                              _vlm.state == VlmState.processing,
                          child: Text(
                            _vlm.statusText,
                            textAlign: TextAlign.center,
                          ),
                        ),

                      if (processingVoiceCommand)
                        TextButton(
                          onPressed: () {
                            _voiceRouter.cancel();
                            unawaited(_vosk.cancel());
                          },
                          child: const Text('Отменить запись'),
                        ),
                    ],
                  ),
                ),
              ),
            ),
            Padding(
              padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 8),
              child: Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  if (_vlmCameraMessage.isNotEmpty)
                    Semantics(
                      liveRegion: true,
                      child: Text(
                        _vlmCameraMessage,
                        textAlign: TextAlign.center,
                        maxLines: 2,
                      ),
                    ),
                  OutlinedButton.icon(
                    onPressed: () =>
                        _executeVoiceCommand(VoiceCommand.describe),
                    icon: const Icon(Icons.volume_up),
                    label: const Text('Что впереди'),
                  ),
                  FilledButton.icon(
                    onPressed: _vlm.isBusy ? null : () => describeEnvironment(),
                    icon: const Icon(Icons.image_search),
                    label: Text(
                      _vlm.isBusy
                          ? (_vlm.state == VlmState.speaking
                                ? 'Озвучиваю описание'
                                : 'Анализирую изображение')
                          : 'Описать окружение',
                    ),
                  ),
                  if (_vlm.isBusy)
                    TextButton(
                      onPressed: cancelEnvironmentDescription,
                      child: const Text('Отменить описание'),
                    ),
                  const SizedBox(height: 4),
                  SizedBox(
                    width: double.infinity,
                    child: ElevatedButton.icon(
                      onPressed: !cameraReady || stopping || starting
                          ? null
                          : running
                          ? () => stopDetection()
                          : startDetection,
                      icon: Icon(running ? Icons.stop : Icons.play_arrow),
                      label: Text(
                        running
                            ? 'Остановить обнаружение'
                            : 'Начать обнаружение',
                      ),
                    ),
                  ),
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }

  // ======================================
  // CLEANUP
  // ======================================

  @override
  void dispose() {
    _wakeRetry?.cancel();
    _wake.onActivation = null;
    _wake.onSignalMeasured = null;
    _wakeResume?.cancel();
    _wake.onChanged = null;
    _wake.onInferenceMeasured = null;
    unawaited(_wake.dispose());
    _vlm.onChanged = null;
    cancelEnvironmentDescription();
    _vlm.dispose();
    ++_session;
    running = false;

    responseTimeout?.cancel();

    WidgetsBinding.instance.removeObserver(this);

    AndroidCameraCameraX.frameAdmission = null;
    AndroidCameraCameraX.frameProfile = null;
    AndroidCameraCameraX.analysisWidth = AndroidCameraCameraX.analysisHeight =
        0;
    _performance.dispose();
    _safetyTts.onSpeakingChanged = null;
    _safetyTts.deferAlert = null;
    _safetyTts.onSpeechStarted = null;
    _safetyTts.onLatencyMeasured = null;
    _safetyTts.onMessageStarted = null;
    _vosk.onStateChanged = null;
    _vosk.onMeasured = null;
    unawaited(_vosk.dispose());
    _vosk.onPartial = null;
    _voiceRouter.cancel();

    unawaited(subscription?.cancel());
    unawaited(socket?.sink.close());

    unawaited(controller?.dispose());

    _encoder.dispose();
    _reconnectTimer?.cancel();
    unawaited(_localYolo.dispose());

    unawaited(_safetyTts.dispose());
    _beta.dispose();

    super.dispose();
  }
}

// ==========================================
// DETECTION PAINTER
// ==========================================

class LiveDetectionPainter extends CustomPainter {
  final List<dynamic> detections;

  final int imageWidth;
  final int imageHeight;

  LiveDetectionPainter({
    required this.detections,
    required this.imageWidth,
    required this.imageHeight,
  });

  @override
  void paint(Canvas canvas, Size size) {
    if (imageWidth <= 0 ||
        imageHeight <= 0 ||
        size.width <= 0 ||
        size.height <= 0) {
      return;
    }

    final fitted = applyBoxFit(
      BoxFit.contain,
      Size(imageWidth.toDouble(), imageHeight.toDouble()),
      size,
    );

    final destination = fitted.destination;

    final scaleX = destination.width / imageWidth;

    final scaleY = destination.height / imageHeight;

    final offsetX = (size.width - destination.width) / 2;

    final offsetY = (size.height - destination.height) / 2;

    final boxPaint = Paint()
      ..color = Colors.greenAccent
      ..strokeWidth = 2.5
      ..style = PaintingStyle.stroke;

    final labelBackground = Paint()
      ..color = Colors.green.shade800
      ..style = PaintingStyle.fill;

    canvas.save();
    canvas.clipRect(Offset.zero & size);

    for (final item in detections) {
      if (item is! Map) continue;

      final bbox = item['bbox'];

      if (bbox is! List || bbox.length < 4) {
        continue;
      }

      if (bbox.take(4).any((value) => value is! num)) {
        continue;
      }

      final x1 = (bbox[0] as num).toDouble() * scaleX + offsetX;

      final y1 = (bbox[1] as num).toDouble() * scaleY + offsetY;

      final x2 = (bbox[2] as num).toDouble() * scaleX + offsetX;

      final y2 = (bbox[3] as num).toDouble() * scaleY + offsetY;

      final rect = Rect.fromLTRB(x1, y1, x2, y2);

      canvas.drawRect(rect, boxPaint);

      final name = russianObjectLabel(item['class_name']?.toString() ?? '');

      final confidence = (item['confidence'] as num?)?.toDouble() ?? 0;

      final distance = (item['distance_m'] as num?)?.toDouble();

      final validDistance =
          distance != null &&
          distance.isFinite &&
          distance >= 0.5 &&
          distance <= 5;

      final label =
          '$name '
          '${(confidence * 100).toStringAsFixed(0)}%'
          '${validDistance ? ' · оценка ≈${distance.toStringAsFixed(1).replaceAll('.', ',')} м' : ''}';

      final textPainter = TextPainter(
        text: TextSpan(
          text: label,
          style: const TextStyle(
            color: Colors.white,
            fontSize: 13,
            fontWeight: FontWeight.bold,
          ),
        ),
        textDirection: TextDirection.ltr,
        maxLines: 1,
        ellipsis: '...',
      )..layout(maxWidth: size.width > 12 ? size.width - 12 : size.width);

      final labelWidth = textPainter.width + 12;

      final labelHeight = textPainter.height + 8;

      final labelX = x1
          .clamp(0.0, (size.width - labelWidth).clamp(0.0, size.width))
          .toDouble();

      final preferredY = y1 - labelHeight;

      final labelY = preferredY >= 0
          ? preferredY
          : y1
                .clamp(0.0, (size.height - labelHeight).clamp(0.0, size.height))
                .toDouble();

      final labelRect = Rect.fromLTWH(labelX, labelY, labelWidth, labelHeight);

      canvas.drawRRect(
        RRect.fromRectAndRadius(labelRect, const Radius.circular(4)),
        labelBackground,
      );

      textPainter.paint(canvas, Offset(labelX + 6, labelY + 4));
    }

    canvas.restore();
  }

  @override
  bool shouldRepaint(covariant LiveDetectionPainter old) {
    return old.imageWidth != imageWidth ||
        old.imageHeight != imageHeight ||
        old.detections != detections;
  }
}
