import 'dart:async';
import 'dart:convert';
import 'dart:math' as math;

import 'package:camera/camera.dart';
import 'package:camera_android_camerax/camera_android_camerax.dart';
import 'package:flutter/foundation.dart'
    show
        ChangeNotifier,
        VoidCallback,
        debugPrint,
        defaultTargetPlatform,
        kReleaseMode,
        TargetPlatform;
import 'package:flutter/services.dart';
import 'package:flutter/widgets.dart' show AppLifecycleState, WidgetsBinding;
import 'package:web_socket_channel/web_socket_channel.dart';

import '../core/app_config.dart';
import '../core/detection.dart';
import '../core/safety_config.dart';
import 'adaptive_yolo_service.dart';
import 'beta_diagnostics.dart';
import 'camera_frame_rate.dart';
import 'geo_context/geo_experiment_log.dart';
import 'geo_context/geo_zone_service.dart';
import 'navigation/location_source.dart';
import 'next_frame_slot.dart';
import 'detection_mode_manager.dart';
import 'app_settings.dart';
import 'detection_watchdog.dart';
import 'device_health_monitor.dart';
import 'field_event_log.dart';
import 'diagnostic_log.dart';
import 'frame_encoder.dart';
import 'frame_quality_monitor.dart';
import 'haptic_alert_service.dart';
import 'lan_connection_service.dart';
import 'local_yolo_service.dart';
import 'performance_report.dart';
import 'safety_tts_service.dart';
import 'vlm_frame_grabber.dart';
import 'vlm_service.dart';
import 'cloud_access.dart';
import 'cloud_vlm_backend.dart';
import 'distance_estimator.dart';
import 'jpeg_crop.dart';
import 'navigation/compass.dart';
import 'navigation/dgis_access.dart';
import 'navigation/dgis_client.dart' show PlaceSearch, WalkingRouter;
import 'navigation/navigation_assistant.dart';
import 'navigation/place_category.dart';
import 'screen_awake.dart';
import 'test_session/test_mode.dart';
import 'text_reader.dart';
import 'voice_command_handler.dart';
import 'voice_command_parser.dart';
import 'voice_command_router.dart';
import 'vosk_service.dart';
import 'wake_word_service.dart';
import 'yolo_acceleration.dart';
import 'yolo_preprocessor.dart' show YoloSampling;
import 'yolo_sweep_service.dart';

/// All live-detection logic behind [LiveCameraPage]: camera stream, offline
/// YOLO / server WebSocket switching, safety speech, wake word + Vosk voice
/// commands and on-demand VLM descriptions. Has no BuildContext, so it can be
/// driven and tested without widgets; the page only renders its state.
class LiveDetectionController extends ChangeNotifier {
  /// [cloud] replaces the app's website access in tests, [yolo] the detector,
  /// [places], [router] and [location] 2GIS and the GPS.
  LiveDetectionController({
    CloudAccess? cloud,
    DgisAccess? dgis,
    LocalYoloService? yolo,
    this._places,
    this._router,
    this._location,
  }) : _cloud = cloud ?? CloudAccess.instance,
       _dgis = dgis ?? DgisAccess.instance,
       _localYolo =
           yolo ??
           (YoloBuildFlags.sweep != ''
               ? YoloSweepService(YoloBuildFlags.sweep)
               : YoloBuildFlags.autoGpu
               ? AdaptiveYoloService()
               : LocalYoloService());

  bool _disposed = false;
  bool get _alive => !_disposed;

  /// Applies [fn] and notifies the page. Safe after dispose (no-op notify).
  void _update([VoidCallback? fn]) {
    fn?.call();
    _syncScreenAwake();
    if (!_disposed) notifyListeners();
  }

  final ScreenAwake _screenAwake = ScreenAwake();

  /// The screen stays on while detection or route guidance runs.
  void _syncScreenAwake() =>
      _screenAwake.set(!_disposed && (running || _navigation.guiding));

  CameraController? cameraController;
  Future<void>? _cameraInitialization;

  WebSocketChannel? socket;
  StreamSubscription<dynamic>? subscription;

  Timer? responseTimeout;

  /// A server reply older than SafetyService.maxFrameGap (1.5 s) is dropped
  /// as stale anyway, so a server this late gives no warnings while local
  /// detection would: switch to it instead of waiting 10 s.
  static const serverReplyTimeout = Duration(seconds: 3);

  /// The first reply on a connection may include the server's model warm-up.
  static const firstServerReplyTimeout = Duration(seconds: 10);
  bool _serverAnswered = false;

  final _encoder = FrameEncoder();
  final DetectionModeManager _modeManager = DetectionModeManager();
  final LocalYoloService _localYolo;
  Timer? _reconnectTimer;
  bool _reconnecting = false;
  static const _forcedOffline = bool.fromEnvironment(
    'OFFLINE_ONLY',
    defaultValue: false,
  );
  bool _offlineOnly = _forcedOffline;
  static const _serverDetection = bool.fromEnvironment('SERVER_DETECTION');
  final _lanDiscovery = LanDiscovery();
  late final _lan = LanConnectionService(
    store: PlatformLanAddressStore(),
    discover: _lanDiscovery.find,
    cancelDiscovery: _lanDiscovery.cancel,
    enabled: !_offlineOnly,
  );

  void _lanChanged() {
    AppConfig.lanServer = _lan.address;
    if (!cloudDescription && !_lan.available && _vlm.isWaitingForAnswer) {
      cancelEnvironmentDescription();
    }
    if (_alive) _update(() {});
  }

  void setOfflineOnly(bool value) {
    if (_forcedOffline && !value) return;
    if (!_forcedOffline) _remember(_settings.copyWith(offlineOnly: value));
    _applyOfflineOnly(value);
  }

  void _applyOfflineOnly(bool value) {
    _update(() => _offlineOnly = value);
    if (value) {
      if (!cloudDescription) cancelEnvironmentDescription();
      _lanDiscovery.cancel();
      _reconnectTimer?.cancel();
    }
    _lan.setEnabled(!value);
  }

  // ======================================
  // SETTINGS KEPT BETWEEN LAUNCHES
  // ======================================

  static const _settingsStore = AppSettingsStore();
  AppSettings _settings = const AppSettings();
  bool _settingsChanged = false;

  Future<void> _loadSettings() async {
    try {
      final saved = await _settingsStore.read();
      // A switch the user has already touched wins over the saved state.
      if (!_alive || _settingsChanged) return;
      _settings = saved;
    } catch (error) {
      debugPrint('SETTINGS not loaded: $error');
      return;
    }
    _safetyTts
      ..warningDetail = _detailFor(_settings.briefWarnings)
      ..speechRate = _settings.speechSpeed.rate;
    _haptics.enabled = _settings.haptics;
    if (_settings.offlineOnly && !_offlineOnly) _applyOfflineOnly(true);
    _update();
  }

  void _remember(AppSettings settings) {
    _settings = settings;
    _settingsChanged = true;
    unawaited(
      _settingsStore
          .write(settings)
          .catchError(
            (Object error) => debugPrint('SETTINGS not saved: $error'),
          ),
    );
  }

  static WarningDetail _detailFor(bool brief) =>
      brief ? WarningDetail.brief : WarningDetail.detailed;

  SpeechSpeed get speechSpeed => _settings.speechSpeed;

  /// The answer is said at the new speed, so the user hears the choice.
  void setSpeechSpeed(SpeechSpeed speed) {
    _remember(_settings.copyWith(speechSpeed: speed));
    _safetyTts.speechRate = speed.rate;
    _update();
    unawaited(
      _safetyTts.speakMessage(
        'Скорость речи: ${speed.label.toLowerCase()}.',
        remember: false,
      ),
    );
  }

  String _offlineModelStatus = 'загрузка';
  int _session = 0;
  Stopwatch? _detectStartup;
  bool _awaitingFirstResult = false;
  // One in-flight inference provides backpressure; avoid additional delay.
  static const int _offlineFrameIntervalMs = 60;
  final NextFrameSlot _nextFrame = NextFrameSlot();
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
  late final WakeSpeechHandoff _wakeSpeech = WakeSpeechHandoff(_wake);
  bool _foreground = true;
  bool _wakeDiagnosticsSuspended = false;
  Timer? _wakeResume;

  void _resumeWake() {
    _wakeResume?.cancel();
    if (!_wakeEnabled ||
        _wakeDiagnosticsSuspended ||
        !_foreground ||
        !_alive ||
        _speechOwnsAudio ||
        processingVoiceCommand) {
      return;
    }
    // Acoustic tail guard after TTS. The native frontend resets and warms up.
    _wakeResume = Timer(const Duration(milliseconds: 350), () {
      if (!_alive ||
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
                _alive) {
              final delay = [1, 2, 5][_wakeRetries++];
              _wakeRetry?.cancel();
              _wakeRetry = Timer(Duration(seconds: delay), _resumeWake);
            }
          },
        ),
      );
    });
  }

  /// Brief warnings by default: "Слева препятствие" for street furniture,
  /// names for stairs, manholes, people and dogs (see [WarningDetail]).
  final SafetyTtsService _safetyTts = SafetyTtsService()
    ..warningDetail = WarningDetail.brief;

  // ======================================
  // SAFETY NET: blind camera, stalled detection, haptics
  // ======================================

  final FrameQualityMonitor _frameQuality = FrameQualityMonitor();
  final HapticAlertService _haptics = HapticAlertService();
  late final DetectionWatchdog _watchdog = DetectionWatchdog(
    onEvent: _onWatchdogEvent,
  );

  late final DeviceHealthMonitor _deviceHealth = DeviceHealthMonitor(
    onEvent: _onDeviceHealthEvent,
  )..onReading = _recordDeviceHealth;

  FieldEventLog get _field => _beta.field;
  String get _modeName => _modeManager.mode.name;

  /// Shown on screen while the camera is blind or detection stalls.
  String systemWarning = '';

  /// Heat/battery state for the UI ("" when normal).
  String deviceHealthText = '';

  void _recordDeviceHealth(DeviceHealth health) {
    _beta.metric('battery_percent', health.batteryPercent?.toDouble());
    _beta.metric('thermal_status', health.thermalStatus.toDouble());
    _beta.metric('battery_celsius', health.batteryCelsius);
    _beta.metric(
      'battery_drain_pct_per_hour',
      _deviceHealth.drainPercentPerHour,
    );
    _beta.metric(
      'frame_interval_ms',
      _deviceHealth.minFrameIntervalMs.toDouble(),
    );
    final hoursLeft = _deviceHealth.estimatedHoursLeft;
    final text = [
      if (_deviceHealth.heat != HeatLevel.normal)
        'Нагрев: ${switch (_deviceHealth.heat) {
          HeatLevel.warm => 'повышенный',
          HeatLevel.hot => 'высокий, частота снижена',
          _ => 'критический, частота снижена',
        }}',
      if (health.batteryPercent != null) 'Батарея ${health.batteryPercent}%',
      if (hoursLeft != null) '≈${hoursLeft.toStringAsFixed(1)} ч работы',
    ].join(' · ');
    if (text != deviceHealthText) _update(() => deviceHealthText = text);
  }

  void _onDeviceHealthEvent(DeviceHealthEvent event) {
    switch (event) {
      case DeviceHealthEvent.overheating:
      case DeviceHealthEvent.criticalHeat:
        _beta.count('overheating');
        _field.add(FieldEventType.overheating, mode: _modeName);
      case DeviceHealthEvent.lowBattery:
        _beta.count('low_battery');
        _field.add(FieldEventType.lowBattery, mode: _modeName);
      case DeviceHealthEvent.cooledDown:
        break;
    }
    final message = DeviceHealthMonitor.messageFor(event, _deviceHealth.health);
    if (message != null && running && voiceEnabled && _alive) {
      unawaited(_safetyTts.speakMessage(message));
    }
  }

  /// Field-test marks (buttons on the main screen).
  Future<void> markMissedObstacle() async {
    _field.markMissedObstacle(mode: _modeName);
    _haptics.signal(HapticPattern.recovered);
    await _safetyTts.speakMessage('Отмечен пропуск препятствия.');
  }

  Future<void> markFalseAlarm() async {
    final attached = _field.markFalseAlarm(mode: _modeName);
    _haptics.signal(HapticPattern.recovered);
    await _safetyTts.speakMessage(
      attached
          ? 'Отмечена ложная тревога.'
          : 'Отмечено. Недавних предупреждений не было.',
    );
  }

  bool get briefWarnings => _safetyTts.warningDetail == WarningDetail.brief;
  void setBriefWarnings(bool brief) {
    _remember(_settings.copyWith(briefWarnings: brief));
    _update(() => _safetyTts.warningDetail = _detailFor(brief));
  }

  bool get hapticsEnabled => _haptics.enabled;
  void setHapticsEnabled(bool enabled) {
    _remember(_settings.copyWith(haptics: enabled));
    _update(() => _haptics.enabled = enabled);
  }

  // ======================================
  // GEO-CONTEXT EXPERIMENT (developer settings)
  // ======================================

  /// Field-test logging (developer settings, off by default). Observes only:
  /// every call into it returns at once while it is off.
  final TestMode testMode = TestMode();

  ThresholdMode _thresholdMode = ThresholdMode.uniform;
  bool _experimentLog = false;
  GeoZoneService? _zones;
  GeoExperimentLog? _expLog;
  int _frameSeq = 0;

  /// Zone of the latest detection result ([ZoneEstimate.off] when neither
  /// the geo-adaptive mode nor the experiment log is on).
  ZoneEstimate zoneEstimate = ZoneEstimate.off;
  String? experimentLogPath;

  /// Why the map gives no zone now (test mode screen).
  String? get zoneError => _zones?.lastError;

  /// The phrase being said, or the last one said.
  String get spokenPhrase => _safetyTts.currentText.isNotEmpty
      ? _safetyTts.currentText
      : _safetyTts.lastSpokenText;

  /// tau(c, z) near roads, crossings, stops and entrances instead of tau(c).
  bool get geoAdaptive => _thresholdMode == ThresholdMode.geo;

  /// Per-frame JSONL log of detections, zones and spoken warnings.
  bool get experimentLog => _experimentLog;
  bool get experimentLogActive => _expLog != null;
  int get frameSeq => _frameSeq;

  /// Both are fixed for one Start..Stop, so every log has a single mode.
  void setGeoAdaptive(bool value) {
    if (running || starting) return;
    _update(
      () => _thresholdMode = value ? ThresholdMode.geo : ThresholdMode.uniform,
    );
  }

  void setExperimentLog(bool value) {
    if (running || starting) return;
    _update(() => _experimentLog = value);
  }

  Future<void> _startGeoContext() async {
    _frameSeq = 0;
    final testing = testMode.enabled;
    if (!geoAdaptive && !_experimentLog && !testing) return;
    final testDirectory = testMode.beginRun(
      mode: _thresholdMode,
      detail: _safetyTts.warningDetail.name,
      savedMap: TestMode.usesSavedMap(_cloud),
    );
    if (_experimentLog || testDirectory != null) {
      try {
        final log = await GeoExperimentLog.open(directory: testDirectory);
        _expLog = log;
        experimentLogPath = log.file.path;
        log.session(
          mode: _thresholdMode,
          source: _modeName,
          // The replay tool needs it: brief mode groups vehicle/obstacle keys.
          extra: {
            'detail': _safetyTts.warningDetail.name,
            'speech_rate': _safetyTts.speechRate,
            if (_localYolo case final AdaptiveYoloService yolo)
              'engines': yolo.state,
          },
        );
        diagnosticLog('GEO LOG ${log.file.path}');
      } catch (error) {
        debugPrint('GEO LOG unavailable: $error');
      }
    }
    final zones = GeoZoneService(
      location: GeolocatorLocationSource.continuous(),
      fetcher: testing ? testMode.zoneFetcher(_cloud) : CloudZoneFetcher(),
      onResponse: (record) => _expLog?.zones(
        testing ? {...record, 't_ms': testMode.nowMs()} : record,
      ),
    );
    _zones = zones;
    unawaited(zones.start());
  }

  Future<void> _stopGeoContext() async {
    final zones = _zones, log = _expLog;
    _zones = null;
    _expLog = null;
    zoneEstimate = ZoneEstimate.off;
    await zones?.stop();
    await log?.close();
    testMode.endRun();
  }

  /// Zone and threshold mode for the result being evaluated now.
  (GeoContext, ZoneEstimate) _geoForFrame() {
    final zone = _zones?.estimate() ?? ZoneEstimate.off;
    zoneEstimate = zone;
    return (GeoContext(zone: zone.zone, mode: _thresholdMode), zone);
  }

  /// Boxes confident enough to draw, crop or measure: the decoder keeps
  /// everything down to 0.10 for the safety loop's per-class thresholds.
  static List<Detection> _shown(
    Iterable<Object?> raw, {
    bool serverModel = false,
  }) => List.unmodifiable(
    Detection.parseAll(raw).where(
      (d) => SafetyService.reportable(
        d.className,
        d.confidence,
        serverModel: serverModel,
      ),
    ),
  );

  void _checkFrameQuality(CameraImage frame) {
    if (!_frameQuality.wantsFrame || frame.planes.isEmpty) return;
    final plane = frame.planes.first;
    final stride = plane.bytesPerRow;
    final event = _frameQuality.update(
      isSampledFrame(frame)
          ? FrameQualityMonitor.measure(
              plane.bytes,
              width: stride,
              height: plane.bytes.length ~/ (3 * stride),
              rowStride: stride,
              frameWidth: frame.width,
              frameHeight: frame.height,
            )
          : FrameQualityMonitor.measure(
              plane.bytes,
              width: frame.width,
              height: frame.height,
              rowStride: stride,
            ),
    );
    if (event == null) return;
    final recovered = event == FrameQualityEvent.recovered;
    _beta.count(recovered ? 'camera_blind_recovered' : 'camera_blind');
    if (event != FrameQualityEvent.stillBlinded) {
      _field.add(
        recovered ? FieldEventType.cameraRecovered : FieldEventType.cameraBlind,
        mode: _modeName,
      );
    }
    _announceSystem(
      FrameQualityMonitor.messageFor(event, _frameQuality.quality),
      recovered ? HapticPattern.recovered : HapticPattern.systemWarning,
      clear: recovered,
    );
  }

  void _onWatchdogEvent(WatchdogEvent event) {
    if (!running || stopping) return;
    if (event == WatchdogEvent.resumed) {
      // The app is back on screen; nothing had failed.
      _announceSystem(
        DetectionWatchdog.messageFor(event),
        HapticPattern.recovered,
        clear: true,
      );
      return;
    }
    final recovered = event == WatchdogEvent.recovered;
    _beta.count(recovered ? 'detection_recovered' : 'detection_stalled');
    if (event != WatchdogEvent.stillStalled) {
      _field.add(
        recovered
            ? FieldEventType.detectionRecovered
            : FieldEventType.detectionStalled,
        mode: _modeName,
      );
    }
    _announceSystem(
      DetectionWatchdog.messageFor(event),
      recovered ? HapticPattern.recovered : HapticPattern.systemWarning,
      clear: recovered,
    );
  }

  void _announceSystem(
    String message,
    HapticPattern pattern, {
    bool clear = false,
  }) {
    _haptics.signal(pattern);
    _update(() => systemWarning = clear ? '' : message);
    if (voiceEnabled && _alive) unawaited(_safetyTts.speakMessage(message));
  }

  void _onDetectionResult(List<SafetyAlert> alerts) {
    _watchdog.resultReceived();
    _haptics.onAlerts(alerts);
    for (final alert in alerts) {
      if (alert.priority >= 2) {
        _field.warning(alert.key, alert.priority, mode: _modeName);
      }
    }
  }

  /// Cloud description (Claude through the project website) once a device
  /// key is entered; it needs only the internet, not the LAN server, so it
  /// also works in offline-only mode. Qwen3-VL 2B on the LAN server stays as
  /// the fallback and the keyless path.
  final CloudAccess _cloud;
  bool get cloudDescription => _cloud.configured;
  bool get cloudAvailable => _cloud.available;
  String? get cloudKeyHint => _cloud.keyHint;

  /// The user's own 2GIS key: places and routes without the website.
  final DgisAccess _dgis;
  String? get dgisKeyHint => _dgis.keyHint;

  /// Places and walking routes can be asked for, either way.
  bool get mapsConfigured => _dgis.configured || _cloud.configured;

  void _cloudChanged() {
    if (_alive) _update(() {});
  }

  /// Saves (or with null removes) the website device key.
  Future<void> setCloudKey(String? key) async {
    cancelEnvironmentDescription();
    await _cloud.setKey(key);
  }

  /// Saves (or with null removes) the user's 2GIS key.
  Future<void> setDgisKey(String? key) => _dgis.setKey(key);

  bool get _vlmReachable =>
      cloudDescription || (!_offlineOnly && _lan.available);

  late final VlmService _vlm = VlmService(
    // Claude (internet), else Qwen3-VL (PC server). Reading text is not here:
    // see [_reader].
    backend: FallbackVlmBackend(
      primary: CloudVlmBackend(_cloud),
      secondary: HttpVlmBackend.configured(
        () => _lan.address!,
        canRequest: () => !_offlineOnly && _lan.available,
        onFailure: _lan.reportFailure,
      ),
      primaryEnabled: () => cloudDescription,
      secondaryAvailable: () => !_offlineOnly && _lan.available,
      // The website gives Claude 25 s. Qwen answers a warm request in about
      // 2.5 s, so after 5 s of silence it races Claude; the first wins.
      primaryTimeout: const Duration(seconds: 30),
      hedgeAfter: const Duration(seconds: 5),
    ),
    timeout: const Duration(seconds: 45),
    canRequest: () => _vlmReachable,
    capture: () => _vlmFrames.capture(),
    speak: (text, owner, isCurrent) =>
        _safetyTts.speakMessage(text, owner: owner, isCurrent: isCurrent),
    cancelSpeech: _safetyTts.cancelMessage,
  );
  late final _vlmFrames = VlmFrameGrabber(
    encoder: _encoder,
    canCapture: () =>
        _alive && running && cameraController?.value.isStreamingImages == true,
    running: () => running,
    sensorOrientation: () =>
        cameraController?.description.sensorOrientation ?? 90,
    activeTask: () => VlmTask.describe,
    busBox: () => null,
    // Hints name only boxes the detector is sure of; the check after the
    // answer uses every class it reported in the last 1.5 s.
    objects: () => ObjectHint.summarize(
      _safetyTts.confirmedObjects(
        minConfidence: SafetyConfig.current.vlmHintMinConfidence,
      ),
    ),
    evidence: () =>
        _safetyTts.recentClasses(SafetyConfig.current.vlmEvidenceWindow),
  );
  String _vlmCameraMessage = '';

  // ======================================
  // READING TEXT: on the phone, apart from the scene description
  // ======================================

  late final TextReader _reader = TextReader(
    capture: _captureText,
    roll: _phoneRoll,
    speak: (text, owner, isCurrent) =>
        _safetyTts.speakMessage(text, owner: owner, isCurrent: isCurrent),
    cancelSpeech: _safetyTts.cancelMessage,
  );
  late final _textFrames = VlmFrameGrabber(
    encoder: _encoder,
    canCapture: () =>
        _alive && cameraController?.value.isStreamingImages == true,
    running: () => _alive,
    sensorOrientation: () =>
        cameraController?.description.sensorOrientation ?? 90,
    activeTask: () => _reader.task,
    busBox: () => _freshBox('Bus'),
    // With detection off this includes starting the camera stream.
    timeout: const Duration(seconds: 5),
  );

  /// Completes when the camera stream borrowed for one picture has stopped.
  Future<void>? _borrowedStream;

  /// A picture for the reader. Detection streams frames anyway; without it
  /// the camera streams just until one frame has arrived.
  Future<VlmFrame> _captureText() async {
    for (var i = 0; i < 60 && starting; i++) {
      await Future<void>.delayed(const Duration(milliseconds: 50));
    }
    if (running) return _textFrames.capture();
    // No await between this check and taking the stream: of two requests that
    // waited for the same stop only one may go on.
    while (_borrowedStream != null) {
      await _borrowedStream;
    }
    final camera = cameraController;
    if (!_alive || running || starting || stopping || camera == null) {
      throw StateError('Camera is not available');
    }
    final stopped = Completer<void>();
    _borrowedStream = stopped.future;
    try {
      await camera.startImageStream(_textFrames.onFrame);
      return await _textFrames.capture();
    } finally {
      // The answer does not wait for the camera to stop.
      unawaited(
        Future(() async {
              // Detection that is starting waits for this stop.
              if (camera.value.isStreamingImages) {
                await camera.stopImageStream();
              }
            })
            .catchError((Object error) {
              debugPrint('TEXT CAMERA STOP: $error');
            })
            .whenComplete(() {
              _borrowedStream = null;
              stopped.complete();
            }),
      );
    }
  }

  /// Sideways tilt, so that text is read with the phone held on its side. Null
  /// when the camera looks steeply up or down: a paper on the table has no
  /// "up" the sensor could know.
  Future<double?> _phoneRoll() async {
    for (var i = 0; i < 6 && _compass.tilt == null; i++) {
      await Future<void>.delayed(const Duration(milliseconds: 50));
    }
    final tilt = _compass.tilt;
    return tilt == null || tilt.pitch.abs() > 60 ? null : tilt.roll;
  }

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
      if (_alive) _update(() => voiceEnabled = enabled);
    },
    navigation: _navigation,
    measureDistance: _measureDistance,
  );

  /// One rotation sensor for navigation (heading) and distance (tilt).
  final NativeCompass _compass = NativeCompass();
  static final _distance = DistanceEstimator(
    cameraHeight:
        double.tryParse(const String.fromEnvironment('CAMERA_HEIGHT_M')) ?? 1.3,
  );
  static const _cameraInfo = MethodChannel('navisense/camera');
  double? _verticalFov;

  Future<String> _measureDistance() async {
    if (!running) return 'Сначала включите обнаружение.';
    final owner = Object();
    _compass.hold(owner);
    try {
      if (_verticalFov == null) {
        try {
          final fov = await _cameraInfo.invokeMethod<double>('backCameraFov');
          if (fov != null && fov >= 40 && fov <= 110) _verticalFov = fov;
        } catch (_) {
          // Typical phone main camera when the characteristics are unavailable.
        }
      }
      for (var i = 0; i < 8 && _compass.tilt == null; i++) {
        await Future<void>.delayed(const Duration(milliseconds: 100));
      }
      final resultAt = lastResult;
      final fresh =
          resultAt != null &&
          DateTime.now().difference(resultAt) <= SafetyService.maxFrameGap;
      return _distance.describe(
        detections: fresh ? detections : const [],
        imageWidth: imageWidth,
        imageHeight: imageHeight,
        tilt: _compass.tilt,
        verticalFov: _verticalFov ?? 66,
        serverModel: _detectionsFromServer,
      );
    } finally {
      _compass.release(owner);
    }
  }

  /// Nearest-place search and spoken walking guidance (2GIS + GPS).
  final PlaceSearch? _places;
  final WalkingRouter? _router;
  final LocationSource? _location;
  late final NavigationAssistant _navigation = NavigationAssistant(
    search: _places,
    router: _router,
    location: _location,
    compass: _compass,
    onGuidingChanged: (_) => _update(),
    speak: (text) async {
      if (!_alive) return;
      lastVoiceReply = text;
      _update(() => navigationText = text);
      await _safetyTts.speakMessage(text);
    },
    voiceBusy: () => _safetyTts.replyPending,
  );

  bool voiceListening = false;
  bool processingVoiceCommand = false;

  String recognizedVoiceText = _voiceActionsAccepted
      ? 'Нажмите микрофон и скажите команду'
      : '';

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

  List<Detection> detections = const [];

  /// [detections] came from the LAN server model, not the on-device one.
  bool _detectionsFromServer = false;

  int imageWidth = 0;
  int imageHeight = 0;

  double processingMs = 0;
  double yoloMs = 0;
  double depthMs = 0;
  double fps = 0;

  final Stopwatch _frameRoundTrip = Stopwatch();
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

  bool _started = false;

  /// Wires services and starts camera/model/TTS initialization. Call once.
  void start() {
    if (_started || _disposed) return;
    _started = true;
    _lan.addListener(_lanChanged);
    // First: a saved "no PC server" must hold before the first LAN query.
    unawaited(
      _loadSettings().whenComplete(() {
        if (_alive) unawaited(_lan.start());
      }),
    );
    _cloud.addListener(_cloudChanged);
    unawaited(_cloud.load());
    _dgis.addListener(_cloudChanged);
    unawaited(_dgis.load());
    _performance.start();
    unawaited(
      BetaPlatform()
          .metadata()
          .then((data) {
            if (_alive) _beta.configure(data);
          })
          .catchError((Object _) {}),
    );
    unawaited(
      BetaPlatform()
          .lastCrash()
          .then((data) {
            if (_alive) _beta.lastCrash = LastCrash.parse(data);
          })
          .catchError((Object _) {}),
    );
    _beta.status('mode', 'stopped');
    _wake.onActivation = _beta.wakeDetected;
    _wake.onSignalMeasured = (peak, rms) {
      _beta.metric('oww_score_peak', peak);
      _beta.metric('microphone_rms', rms);
    };
    unawaited(testMode.load());
    _vlm.onTrace = testMode.vlm;
    _reader
      ..onTrace = testMode.vlm
      ..onChanged = () {
        if (_alive) _update(() {});
      };
    _safetyTts
      ..onTrack = testMode.track
      ..onSpeechTrace = testMode.speech;
    _wake.onChanged = () {
      testMode.wakeListening(_wake.isListening);
      if (!_alive) return;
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
      _update(() {});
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
      if (_alive) _update(() {});
    };
    _vosk.onStateChanged = (state) {
      if (!_alive) return;
      _beta.status('vosk', state.name);
      if (state == VoskState.error) _beta.error('vosk', 'recognition_failed');
      _update(() => voiceListening = state == VoskState.listening);
    };
    _vosk.onPartial = (text) {
      if (_alive) _update(() => recognizedVoiceText = 'Слышу речь…');
    };
    _vosk.onMeasured = (metrics) {
      testMode.voiceRecognized(
        _vosk.rawText,
        cmdEndMs: (metrics['command_end_elapsed_ms'] as num?)?.toInt(),
        finalMs: (metrics['final_elapsed_ms'] as num?)?.toInt(),
      );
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
          if (_alive) _update(() => recognizedVoiceText = 'Vosk: $error');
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
    AndroidCameraCameraX.frameSampling = _sampleCameraFrame;
    AndroidCameraCameraX.frameProfile = kReleaseMode
        ? null
        : (metrics) {
            for (final metric in metrics.entries) {
              _performance.record(metric.key, metric.value.toDouble());
            }
          };
    _safetyTts.onAlertSpoken = (alert, timing) =>
        _expLog?.speech(alert, timing: timing);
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
      if (speaking && _wakeEnabled) {
        await _wakeSpeech.begin(
          canMute:
              !processingVoiceCommand &&
              !_vosk.isListening &&
              !_vosk.isProcessing,
        );
      }
      await _vosk.setSpeaking(speaking);
      if (speaking) {
        final releaseMs = release.elapsedMicroseconds / 1000;
        _performance.record('microphone_release_ms', releaseMs);
        _beta.metric(
          _wakeSpeech.muted ? 'microphone_mute_ms' : 'microphone_release_ms',
          releaseMs,
        );
      }
      if (_alive) _update(() => voiceListening = false);
      if (!speaking && !await _wakeSpeech.end()) _resumeWake();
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
    WidgetsBinding.instance.addPostFrameCallback((_) async {
      if (!_alive) return;
      // Detection first; the reader's models then load in the background.
      await _preloadLocalYolo();
      if (!_alive) return;
      await _reader.warmUp();
      // Last: nothing else loads while the graphics driver compiles the model.
      _prepareGpu();
    });

    unawaited(
      _safetyTts.initialize().then<void>(
        (_) {
          if (_alive) {
            _beta.status('tts', 'ready');
            _update(() {});
          }
        },
        onError: (Object error) {
          if (_alive) {
            _beta.status('tts', 'unavailable');
            _beta.error('tts', 'init_failed');
          }
          debugPrint('TTS initialization error: $error');
          if (_alive) _update(() {});
        },
      ),
    );
  }

  /// Offers the detector the phone's GPU; detection works without it.
  void _prepareGpu() {
    final yolo = _localYolo;
    if (!_alive || yolo is! AdaptiveYoloService) return;
    void show() {
      if (_alive) _beta.detectorEngine = yolo.summary;
    }

    yolo.onEngine = (event, data) {
      show();
      _expLog?.note(event, data);
    };
    unawaited(yolo.prepareGpu(idle: !running && !starting).whenComplete(show));
  }

  Future<void> _preloadLocalYolo() async {
    _beta.status('yolo', 'loading');
    try {
      await _localYolo.initialize();
      if (_alive) {
        _beta.status('yolo', 'ready');
        _update(() => _offlineModelStatus = 'готова');
      }
    } catch (error) {
      debugPrint('OFFLINE PRELOAD ERROR: $error');
      if (_alive) {
        _beta.status('yolo', 'unavailable');
        _beta.error('yolo', 'init_failed');
        _update(() => _offlineModelStatus = 'недоступна');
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
    diagnosticLog(
      'DETECT PERF mode=$mode detect_startup_ms='
      '${(_detectStartup!.elapsedMicroseconds / 1000).toStringAsFixed(2)}',
    );
  }

  void handleLifecycle(AppLifecycleState state) {
    _foreground = state == AppLifecycleState.resumed;
    _lan.setForeground(_foreground);
    if (!_foreground) {
      testMode.background();
      _beta.interruptTrial('background');
      _voiceRouter.cancel();
      unawaited(_vosk.cancel());
      voiceListening = false;
      _wakeResume?.cancel();
      _wakeRetry?.cancel();
      if (_wakeEnabled) unawaited(_wake.stop());
    }
    if (state != AppLifecycleState.resumed) {
      cancelEnvironmentDescription();
      cancelReading();
    }
    if (state == AppLifecycleState.resumed) {
      unawaited(_lan.check());
      _wakeRetries = 0;
      _safetyTts.setEnabled(voiceEnabled);
      _watchdog.resume();
      _resumeWake();
    } else if (state == AppLifecycleState.paused ||
        state == AppLifecycleState.detached) {
      _safetyTts.setEnabled(false);

      unawaited(_safetyTts.stop());
      if (state == AppLifecycleState.paused && running && !stopping) {
        // The power or Home button silences every warning. A blind user has
        // no other way to notice it.
        _watchdog.suspend();
        _announceSystem(
          DetectionWatchdog.backgroundMessage,
          HapticPattern.background,
        );
      }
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
        fps: await readSupportedCameraFps(selected.name),
        imageFormatGroup: ImageFormatGroup.nv21,
      );

      await camera.initialize();

      await camera.lockCaptureOrientation(DeviceOrientation.portraitUp);

      if (!_alive) {
        await camera.dispose();
        return;
      }

      _update(() {
        cameraController = camera;
        status = 'Камера готова';
      });
    } catch (error) {
      if (_alive) {
        _update(() {
          status = 'Ошибка камеры. Проверьте разрешение и повторите запуск.';
        });
      }
    }
  }

  // ======================================
  // START DETECTION
  // ======================================

  Future<void> startDetection() async {
    if (running || stopping || starting || !_alive) return;
    if (cameraController?.value.isInitialized != true) await initializeCamera();
    if (!_alive) return;
    final camera = cameraController;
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
    _offlineYoloFailures = 0;
    _detectStartup = Stopwatch()..start();
    _awaitingFirstResult = true;
    final wasPreloaded = _localYolo.isReady;
    _update(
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
        if (_offlineOnly || !_serverDetection || _lan.address == null) rethrow;
        final channel = await _modeManager.tryConnect(serverUrl);
        if (!_alive || session != _session) {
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
        if (!_alive || session != _session) {
          unawaited(channel.sink.close());
          return;
        }
        _attachConnectedSocket(channel);
      }
      if (!_alive || (!_modeManager.isConnected && session != _session)) {
        return;
      }
      if (!_modeManager.isConnected) _modeManager.setOffline();
      _offlineModelStatus = _localYolo.isReady ? 'готова' : 'недоступна';
      running = true;
      waitingForResponse = false;
      _localYolo.beginSession();
      _nextFrame.clear();
      lastResult = null;
      lastSent = DateTime.fromMillisecondsSinceEpoch(0);
      await _startGeoContext();
      await _borrowedStream;
      if (!_alive || !running) return;

      await camera.startImageStream(processFrame);
      if (!_alive || !running) return;
      _frameQuality.reset();
      _haptics.reset();
      _watchdog.start();
      _deviceHealth.start();
      _field.add(FieldEventType.sessionStart, mode: _modeName);
      diagnosticLog(
        'DETECT PERF detect_stream_start_ms='
        '${(_detectStartup!.elapsedMicroseconds / 1000).toStringAsFixed(2)} '
        'preloaded=$wasPreloaded mode=${_modeManager.mode.name}',
      );
      if (_modeManager.isOffline) {
        _startReconnectTimer();
        // Server negotiation runs in parallel with working local detection.
        if (!_offlineOnly) unawaited(_reconnectIfPossible());
      }
      _update(() {
        status = _modeManager.isConnected
            ? 'Подключено: обнаружение и глубина'
            : 'Автономный режим: обнаружение и голос, расстояние недоступно';
      });
    } catch (error) {
      await stopDetection(
        errorMessage: 'Обнаружение недоступно. Повторите запуск.',
      );
      if (voiceEnabled && _alive) {
        await _safetyTts.speakMessage('Внимание. Обнаружение недоступно.');
      }
    } finally {
      starting = false;
      if (_alive) _update(() {});
    }
  }

  void _attachConnectedSocket(WebSocketChannel channel) {
    _reconnectTimer?.cancel();
    ++_session;
    _safetyTts.resetScene();
    _localYolo.cancelPending();
    _nextFrame.clear();
    waitingForResponse = false;
    lastResult = null;
    _serverAnswered = false;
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
    if (_offlineOnly || !_serverDetection) return;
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
        _offlineOnly ||
        !_serverDetection ||
        _lan.address == null) {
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
      if (!_alive ||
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
      _update(() {
        detections = const [];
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
    _nextFrame.clear();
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

    if (!_alive || !running || stopping || session != _session) return;
    _update(() => status = 'Переключение в автономный режим: $reason');
    try {
      await _localYolo.initialize();
      if (!_alive || !running || stopping || session != _session) return;
      _modeManager.setOffline();
      _localYolo.beginSession();
      _nextFrame.clear();
      _startReconnectTimer();
      _update(() {
        detections = const [];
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
      if (voiceEnabled && _alive) {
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
      if (voiceEnabled && _alive) {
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
    _nextFrame.cameraFrame();
    if (!const bool.fromEnvironment('CAMERA_EARLY_DROP', defaultValue: true)) {
      return true;
    }
    if (_textFrames.wantsFrame || (running && _vlmFrames.wantsFrame)) {
      return true;
    }
    return running &&
        !stopping &&
        (!_modeManager.isOffline ||
            (!waitingForResponse && !_localYolo.isBusy) ||
            _wantsNextFrame);
  }

  YoloSampling? _sampling;
  final Stopwatch _samplingTurns = Stopwatch()..start();

  /// The detector needs a tenth of a frame's bytes; copying the rest costs
  /// time on the main thread. Whoever needs a picture gets the whole frame.
  FrameSampling? _sampleCameraFrame(int width, int height) {
    if (YoloBuildFlags.frameSampling == 'off' ||
        YoloBuildFlags.frameSampling == 'turns' &&
            (_samplingTurns.elapsedMilliseconds ~/ 8000).isEven) {
      return null;
    }
    if (!running ||
        stopping ||
        !_modeManager.isOffline ||
        _textFrames.wantsFrame ||
        _vlmFrames.wantsFrame) {
      return null;
    }
    // The result this frame will get: one more is on its way while busy.
    final seq = _frameSeq + (_localYolo.isBusy ? 2 : 1);
    if (testMode.wantsPicture(seq)) return null;
    final inputWidth = _localYolo.inputWidth;
    final inputHeight = _localYolo.inputHeight;
    if (inputWidth == 0 || inputHeight == 0) return null;
    final rotation = _rotationOf(width, height);
    var sampling = _sampling;
    if (sampling == null ||
        !sampling.matches(width, height, rotation, inputWidth, inputHeight)) {
      sampling = _sampling = YoloSampling(
        width: width,
        height: height,
        rotation: rotation,
        inputWidth: inputWidth,
        inputHeight: inputHeight,
      );
    }
    return FrameSampling(columns: sampling.columns, rows: sampling.rows);
  }

  /// The detector is about to finish and a frame taken now can start right
  /// after it. Off while the heat or battery policy slows detection down:
  /// then the pause between frames is intended.
  bool get _wantsNextFrame =>
      running &&
      !stopping &&
      _modeManager.isOffline &&
      waitingForResponse &&
      _localYolo.isBusy &&
      _deviceHealth.minFrameIntervalMs == 0 &&
      _nextFrame.wantsFrame;

  int _frameRotation(CameraImage frame) =>
      _rotationOf(frame.width, frame.height);

  int _rotationOf(int width, int height) {
    if (width <= height) return 0;
    final sensor = cameraController?.description.sensorOrientation ?? 90;
    return ((sensor % 360) + 360) % 360;
  }

  void processFrame(CameraImage frame) {
    // One requested frame; never await VLM from the detection pipeline.
    if (!isSampledFrame(frame)) {
      _vlmFrames.onFrame(frame);
      _textFrames.onFrame(frame);
    }
    if (defaultTargetPlatform != TargetPlatform.android) {
      _performance.cameraFrame();
    }
    if (running && !stopping) _checkFrameQuality(frame);
    if (_wantsNextFrame) {
      _nextFrame.put(frame, _frameRotation(frame));
      return;
    }
    if (!running || waitingForResponse || stopping) {
      return;
    }

    // Drop frames before copying NV21/JPEG. Cancellation never opens the
    // native slot until the actual old reply has drained.
    if (_modeManager.isOffline && _localYolo.isBusy) return;
    if (_modeManager.isConnected && _encoder.isBusy) return;
    final now = DateTime.now();

    // Heat/battery policy may slow analysis; it never stops warnings.
    final interval = math.max(
      _modeManager.isOffline ? _offlineFrameIntervalMs : frameIntervalMs,
      _deviceHealth.minFrameIntervalMs,
    );
    if (now.difference(lastSent).inMilliseconds < interval) return;

    waitingForResponse = true;
    lastSent = now;
    _frameRoundTrip
      ..reset()
      ..start();

    final rotation = _frameRotation(frame);

    if (_modeManager.isOffline) {
      unawaited(_processOfflineFrame(frame, rotation));
    } else if (_modeManager.isConnected) {
      unawaited(_sendFrame(frame, rotation));
    } else {
      waitingForResponse = false;
    }
  }

  int _serverFrameErrors = 0;

  /// Offline YOLO errors in a row that are retried before detection stops.
  static const maxOfflineYoloRetries = 2;
  int _offlineYoloFailures = 0;

  /// [arrived] runs since the camera delivered a frame that waited in
  /// [_nextFrame]; its age and the latency metrics include that wait.
  Future<void> _processOfflineFrame(
    CameraImage frame,
    int rotation, {
    Stopwatch? arrived,
  }) async {
    final session = _session;
    final frameWatch = arrived ?? (Stopwatch()..start());
    // The next frame took over [waitingForResponse].
    var handedOver = false;
    try {
      // Connected Mode continues using the original JPEG/WebSocket encoder.
      // Offline Mode reads NV21 directly and avoids the JPEG round-trip.
      _nextFrame.begin();
      final result = await _localYolo.detectNv21(frame, rotation);
      _offlineYoloFailures = 0;
      if (!_alive ||
          !running ||
          session != _session ||
          !_modeManager.isOffline ||
          stopping) {
        return;
      }
      _nextFrame.finish();
      cameraToResultMs = frameWatch.elapsedMicroseconds / 1000;
      // Before the safety loop and the UI update of this result, so the
      // detector works while they run.
      final next = _nextFrame.take();
      if (next != null && _deviceHealth.minFrameIntervalMs == 0) {
        handedOver = true;
        lastSent = DateTime.now();
        _performance.record(
          'next_frame_wait_ms',
          next.arrived.elapsedMicroseconds / 1000,
        );
        unawaited(
          _processOfflineFrame(
            next.image,
            next.rotation,
            arrived: next.arrived,
          ),
        );
      }
      _beta.status('mode', 'offline');
      _beta.status('yolo', 'ready');
      _beta.metric('camera_to_yolo_ms', cameraToResultMs);
      _beta.metric('yolo_inference_ms', result.yoloMs);
      _logFirstDetectionResult('offline');
      final (geo, zone) = _geoForFrame();
      final seq = ++_frameSeq;
      final frameAgeMs = frameWatch.elapsedMicroseconds / 1000;
      testMode.frameStarts(seq, zone);
      final alerts = _safetyTts.onDetections(
        detections: result.detections,
        imageWidth: result.imageWidth,
        imageHeight: result.imageHeight,
        frameAgeMs: frameAgeMs,
        geo: geo,
        frameSeq: seq,
      );
      _expLog?.frame(
        seq: seq,
        mode: _thresholdMode,
        zone: zone,
        source: 'offline',
        detections: result.detections,
        imageWidth: result.imageWidth,
        imageHeight: result.imageHeight,
        frameAgeMs: frameAgeMs,
        alerts: alerts,
        engine: result.engine,
        modelMs: result.yoloMs,
        sampled: isSampledFrame(frame),
        limitMs: _deviceHealth.minFrameIntervalMs,
      );
      testMode.frame(
        detections: result.detections,
        imageWidth: result.imageWidth,
        imageHeight: result.imageHeight,
        frameAgeMs: frameAgeMs,
        image: frame,
        rotation: rotation,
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
      _onDetectionResult(alerts);
      final now = DateTime.now();
      final elapsed = lastResult == null
          ? _detectStartup?.elapsedMicroseconds ?? 0
          : now.difference(lastResult!).inMicroseconds;
      lastResult = now;
      _update(() {
        detections = _shown(result.detections);
        _detectionsFromServer = false;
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
      // One bad frame or a crashed worker isolate should not end detection:
      // restart the worker (initialize() is a no-op while it is alive) and
      // keep going; stop only after repeated failures in a row.
      if (running &&
          _modeManager.isOffline &&
          !stopping &&
          ++_offlineYoloFailures <= maxOfflineYoloRetries) {
        _beta.status('yolo', 'retry');
        try {
          await _localYolo.initialize();
          if (session == _session) return;
        } catch (retryError) {
          debugPrint('OFFLINE YOLO RESTART FAILED: $retryError');
        }
      }
      if (session != _session) return;
      if (running && _modeManager.isOffline && !stopping) {
        await stopDetection(
          errorMessage: 'Обнаружение недоступно: ошибка локальной модели',
        );
        if (voiceEnabled && _alive) {
          await _safetyTts.speakMessage('Ошибка локального обнаружения.');
        }
      }
    } finally {
      if (!handedOver && session == _session && _modeManager.isOffline) {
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

      responseTimeout = Timer(
        _serverAnswered ? serverReplyTimeout : firstServerReplyTimeout,
        () {
          if (running) {
            unawaited(_switchToOffline('Сервер не ответил вовремя'));
          }
        },
      );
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
    if (!_alive || !running || !_modeManager.isConnected) return;

    try {
      final data = jsonDecode(message as String) as Map<String, dynamic>;

      if (!data.containsKey('detections')) {
        if (data.containsKey('error')) {
          // The server rejected this one frame but keeps the connection:
          // release the reply timeout; finally lets the next frame go.
          responseTimeout?.cancel();
          responseTimeout = null;
          _serverAnswered = true;
          _serverFrameErrors++;
          debugPrint('Server frame error: ${data['error']}');
          _beta.metric('server_frame_errors', _serverFrameErrors.toDouble());
        }
        return;
      }
      _logFirstDetectionResult('connected');

      responseTimeout?.cancel();
      responseTimeout = null;
      _serverAnswered = true;

      final frameDetections = data['detections'] as List<dynamic>? ?? [];
      final frameWidth = (data['image_width'] as num?)?.toInt() ?? 0;
      final frameHeight = (data['image_height'] as num?)?.toInt() ?? 0;
      // Same visual policy and same speaker in both modes. Do not forward
      // arbitrary server prose or experimental distance_m values to speech.
      final (geo, zone) = _geoForFrame();
      final seq = ++_frameSeq;
      final frameAgeMs = _frameRoundTrip.elapsedMicroseconds / 1000;
      testMode.frameStarts(seq, zone);
      final alerts = _safetyTts.onDetections(
        detections: frameDetections,
        imageWidth: frameWidth,
        imageHeight: frameHeight,
        allowReliableDepth: data['depth_enabled'] == true,
        frameAgeMs: frameAgeMs,
        serverModel: true,
        geo: geo,
        frameSeq: seq,
      );
      _expLog?.frame(
        seq: seq,
        mode: _thresholdMode,
        zone: zone,
        source: 'server',
        detections: frameDetections,
        imageWidth: frameWidth,
        imageHeight: frameHeight,
        frameAgeMs: frameAgeMs,
        alerts: alerts,
        serverModel: true,
      );
      testMode.frame(
        detections: frameDetections,
        imageWidth: frameWidth,
        imageHeight: frameHeight,
        frameAgeMs: frameAgeMs,
      );
      _performance.yoloResult();
      _onDetectionResult(alerts);
      final roundTrip = _frameRoundTrip.elapsedMicroseconds / 1000;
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

      _update(() {
        detections = _shown(frameDetections, serverModel: true);
        _detectionsFromServer = true;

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

  Future<void> _executeVoiceCommand(
    VoiceCommand command, {
    PlaceQuery? place,
  }) async {
    try {
      final reply = await _commandHandler.handleCommand(command, place: place);
      if (!_alive) return;
      if (command != VoiceCommand.repeat) {
        lastVoiceReply = reply;
      }
      await _safetyTts.speakMessage(
        reply,
        remember: command != VoiceCommand.repeat,
      );
    } catch (error) {
      debugPrint('Voice command failed: $error');

      if (_alive) {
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
    if (running) _field.add(FieldEventType.sessionStop, mode: _modeName);
    _watchdog.stop();
    _deviceHealth.stop();
    _frameQuality.reset();
    _beta.status('mode', 'stopped');
    cancelEnvironmentDescription();
    cancelReading();
    if (stopping) return;

    stopping = true;
    ++_session;
    _awaitingFirstResult = false;
    _localYolo.cancelPending();
    _nextFrame.clear();
    _reconnectTimer?.cancel();
    _modeManager.setUnavailable();
    running = false;
    waitingForResponse = false;

    responseTimeout?.cancel();
    responseTimeout = null;

    await _safetyTts.stop();
    await _stopGeoContext();

    try {
      await subscription?.cancel();
      subscription = null;

      final camera = cameraController;

      if (camera != null && camera.value.isStreamingImages) {
        await camera.stopImageStream();
      }

      await socket?.sink.close().timeout(const Duration(milliseconds: 600));
      socket = null;
    } catch (error) {
      debugPrint('Stop error: $error');
    } finally {
      stopping = false;

      if (_alive) {
        _update(() {
          detections = const [];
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
          systemWarning = '';
        });
        _prepareGpu();
      }
    }
  }

  // ======================================
  // PUSH-TO-TALK VOICE INPUT
  // ======================================

  /// Largest box of [className] on the latest fresh YOLO result.
  NormalizedBox? _freshBox(String className) {
    final resultAt = lastResult;
    if (resultAt == null ||
        DateTime.now().difference(resultAt) > SafetyService.maxFrameGap) {
      return null;
    }
    return largestBox(detections, className, imageWidth, imageHeight);
  }

  /// «прочитай»: signs and labels in the frame.
  Future<String?> readText() => _read(VlmTask.read);

  /// «какой автобус»: route number, the frame cropped to the bus.
  Future<String?> whichBus() => _read(VlmTask.bus);

  /// Counts spoken requests about the picture: a newer one replaces the one
  /// before it, also while that one is still being announced.
  int _pictureRequest = 0;

  /// Works with detection off, without a connection and while a description
  /// waits for its server: that description is dropped.
  Future<String?> _read(VlmTask task) async {
    if (!_alive) return null;
    final request = ++_pictureRequest;
    cancelEnvironmentDescription();
    cancelReading();
    _update(() => _vlmCameraMessage = '');
    if (!cameraReady) {
      const message = 'Камера не готова. Проверьте разрешение на камеру.';
      _update(() => _vlmCameraMessage = message);
      testMode.voiceError('camera_unavailable');
      await _safetyTts.speakMessage(message);
      return null;
    }
    final notice = task == VlmTask.bus
        ? 'Смотрю номер автобуса'
        : 'Читаю, подождите';
    testMode.voiceAck(notice);
    final owner = Object();
    _compass.hold(owner);
    try {
      // Said while the picture is being read; the answer follows it.
      unawaited(_safetyTts.speakMessage(notice, remember: false));
      final answer = await _reader.read(task);
      if (request == _pictureRequest) {
        testMode.voiceAnswer(answer, _reader.lastMeasurement);
      }
      // Times only, never the text: a sign may hold a name or an address.
      if (_reader.lastMeasurement case final times?) {
        _expLog?.note('reading', {
          'task': task.name,
          for (final key in [
            'frame_acquisition_ms',
            'capture_preprocessing_ms',
            'ocr_ms',
            'full_response_ms',
          ])
            key: (times[key] as num?)?.round(),
        });
      }
      return answer;
    } finally {
      _compass.release(owner);
    }
  }

  void cancelReading() {
    // The service first: the failed capture is then not spoken.
    _reader.cancel();
    _textFrames.cancel();
  }

  Future<String?> describeEnvironment() async =>
      await _announceDescription() ? _awaitDescription() : null;

  /// Checks that a description is possible and says that it starts.
  Future<bool> _announceDescription() async {
    if (!_alive) return false;
    if (!_vlmReachable) {
      final message = _offlineOnly
          ? 'Сеть отключена в автономном режиме'
          : 'Подробное описание недоступно. Проверьте подключение к серверу';
      _update(() => _vlmCameraMessage = message);
      testMode.voiceError('vlm_unreachable');
      await _safetyTts.speakMessage(message);
      return false;
    }
    if (!running || cameraController?.value.isStreamingImages != true) {
      const message = 'Сначала нажмите «Начать обнаружение»';
      _update(() => _vlmCameraMessage = message);
      testMode.voiceError('detection_off');
      await _safetyTts.speakMessage(message);
      return false;
    }
    if (_vlm.isBusy) {
      testMode.voiceError('vlm_busy');
      return false;
    }
    final request = ++_pictureRequest;
    cancelReading();
    _update(() => _vlmCameraMessage = '');
    final notice = cloudDescription
        ? 'Смотрю, подождите'
        : 'Запрашиваю подробное описание на сервере';
    testMode.voiceAck(notice);
    await _safetyTts.speakMessage(notice);
    return _alive && _foreground && running && request == _pictureRequest;
  }

  Future<String?> _awaitDescription() async {
    final answer = await _vlm.describe();
    testMode.voiceAnswer(answer, _vlm.lastMeasurement);
    return answer;
  }

  void cancelEnvironmentDescription() {
    // Same order as before: the service is cancelled before the pending
    // capture fails, so the failure is not spoken.
    _vlm.cancel();
    _vlmFrames.cancel();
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
    final camera = cameraController;
    cameraController = null;
    await camera?.dispose();
    if (_alive) _update(() {});
  }

  VoskService get diagnosticVosk {
    if (kReleaseMode &&
        !const bool.fromEnvironment('VOSK_DIAGNOSTICS_ENABLED')) {
      throw StateError('Explicit diagnostics build required');
    }
    return _vosk;
  }

  /// The description a voice command asked for, until it is answered. It does
  /// not hold the voice session: «Эй, Нави» keeps listening, and a new command
  /// replaces a description whose server does not answer.
  Future<void>? _voiceDescription;

  Future<void> activateVoiceCommand({bool fromWake = false}) async {
    final wake = fromWake ? _wake.lastDetection : null;
    final wakeMs = (wake?['elapsed_ms'] as num?)?.toInt();
    final wakeScore = (wake?['score'] as num?)?.toDouble();
    if (!_alive || _speechOwnsAudio) {
      if (fromWake) {
        testMode.wakeWithoutCommand(
          'app_speaking',
          wakeMs: wakeMs,
          score: wakeScore,
        );
      }
      return;
    }
    if (_vosk.isListening) {
      await _vosk.stopListening();
      return;
    }
    if (processingVoiceCommand) {
      testMode.voiceError('cancelled_by_button');
      _voiceRouter.cancel();
      await _vosk.cancel();
      return;
    }
    _update(() => processingVoiceCommand = true);
    final waiting = _voiceDescription;
    if (waiting != null) {
      cancelEnvironmentDescription();
      await waiting; // at once: its log row ends before the new one begins
    }
    testMode.voiceBegin(fromWake: fromWake, wakeMs: wakeMs, score: wakeScore);
    Future<String?>? description;
    int? id;
    try {
      final pending = _vosk.startListening();
      id = _vosk.session;
      _voiceRouter.begin(id);
      final text = await pending;
      if (_alive && !_speechOwnsAudio && text == null && _vosk.isCurrent(id)) {
        _beta.count('no_command');
        _beta.error('vosk', 'no_command');
        testMode.voiceError('no_command');
        if (fromWake) {
          await _safetyTts.speakMessage(
            'Команда не распознана. Повторите после «Эй, Нави».',
          );
        }
        return;
      }
      if (_alive && _speechOwnsAudio && text == null && _safetyTts.isWarning) {
        // A safety warning took the microphone mid-command. The warning wins,
        // but the command is no longer dropped silently.
        _beta.count('vosk_interrupted_by_warning');
        testMode.voiceError('interrupted_by_warning');
        diagnosticLog('VOSK INTERRUPTED session=$id reason=safety_warning');
        unawaited(
          _safetyTts.speakMessage(
            'Команда прервана предупреждением. Повторите после «Эй, Нави».',
          ),
        );
        return;
      }
      if (!_alive || _speechOwnsAudio || text == null || !_vosk.isCurrent(id)) {
        testMode.voiceError('cancelled');
        return;
      }
      final command = _voiceRouter.route(
        text,
        session: id,
        isFinal: true,
        alternatives: _vosk.alternatives,
        freeText: _vosk.freeText,
      );
      diagnosticLog(
        'VOSK ROUTE session=$id command=${command.name} camera_active=$running',
      );
      _beta.recognized(command);
      testMode.voiceMatched(
        command.name,
        // A place name is heard without the command grammar.
        recognized: command == VoiceCommand.findPlace ? _vosk.freeText : null,
      );
      if (command == VoiceCommand.unknown) {
        testMode.voiceError('rejected: ${_voiceRouter.lastRejection}');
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
        diagnosticLog(
          'VOSK REJECT reason=${_voiceRouter.lastRejection} candidate=${_voiceRouter.primaryCandidate.name}',
        );
      }
      final place = _voiceRouter.lastPlace;
      _update(
        () => recognizedVoiceText =
            command == VoiceCommand.findPlace && place != null
            ? 'Найти: ${place.spoken}'
            : betaCommandLabels[command]!,
      );
      final actionsEnabled =
          (_voiceActionsAccepted ||
          (fromWake &&
              _wakeEnabled &&
              const bool.fromEnvironment(
                'OWW_ACTIONS_ENABLED',
                defaultValue: true,
              )));
      final execute = actionsEnabled && command != VoiceCommand.unknown;
      if (!execute) testMode.voiceError('not_executed');
      if (!actionsEnabled && command != VoiceCommand.unknown) {
        _update(
          () => recognizedVoiceText =
              '$recognizedVoiceText — только проверка, не выполнено. '
              'Команды работают после «Эй, Нави»',
        );
      }
      if (fromWake && command == VoiceCommand.unknown) {
        await _safetyTts.speakMessage(
          'Команда не распознана. Повторите попытку.',
        );
      }
      if (execute) {
        if (!_vosk.beginExecution(id)) {
          testMode.voiceError('cancelled');
          return;
        }
        if (command == VoiceCommand.describeEnvironment) {
          if (await _announceDescription()) description = _awaitDescription();
        } else if (command == VoiceCommand.readText) {
          await readText();
        } else if (command == VoiceCommand.whichBus) {
          await whichBus();
        } else {
          await _executeVoiceCommand(command, place: _voiceRouter.lastPlace);
        }
      }
      lastVoiceAction = {
        'session': id,
        'command': command.name,
        'raw_text': text,
        'free_text': _vosk.freeText,
        'place': place?.query,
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
      diagnosticLog(
        'VOSK ACTION session=$id command=${command.name} running=$running',
      );
    } catch (error) {
      _beta.count('voice_errors');
      _beta.error('vosk', 'recognition_failed');
      testMode.voiceError('$error');
      debugPrint('VOSK COMMAND ERROR code=recognition_failed');
      if (_alive) {
        _update(
          () => recognizedVoiceText =
              'Не удалось распознать команду. Повторите попытку.',
        );
      }
    } finally {
      _beta.commandFinished();
      if (description == null) {
        testMode.voiceFinish();
      } else {
        _voiceDescription = description.whenComplete(() {
          _voiceDescription = null;
          testMode.voiceFinish();
        });
      }
      if (id != null) _vosk.endExecution(id);
      if (_alive) _update(() => processingVoiceCommand = false);
      _resumeWake();
    }
  }

  BetaDiagnostics get betaDiagnostics => _beta;

  // ======================================
  // PUBLIC STATE AND ACTIONS FOR THE PAGE
  // ======================================

  bool get cameraReady => cameraController?.value.isInitialized == true;
  String get offlineModelStatus => _offlineModelStatus;
  String get lanLabel => _lan.label;
  Uri? get lanAddress => _lan.address;
  bool get offlineOnly => _offlineOnly;
  bool get offlineOnlyLocked => _forcedOffline;
  bool get isOffline => _modeManager.isOffline;
  bool get isConnected => _modeManager.isConnected;
  bool get speechOwnsAudio => _speechOwnsAudio;
  bool get ttsReady => _safetyTts.offlineVoiceReady;
  String? get ttsError => _safetyTts.lastError;
  VoskState get voskState => _vosk.state;
  bool get wakeEnabled => _wakeEnabled;
  bool get voiceActionsAccepted => _voiceActionsAccepted;
  String? get wakeError => _wake.lastError;
  bool get wakeListening => _wake.isListening;
  VlmService get vlm => _vlm;
  TextReader get reader => _reader;
  String get vlmCameraMessage => _vlmCameraMessage;

  void setVoiceEnabled(bool enabled) {
    _safetyTts.setEnabled(enabled);
    _update(() => voiceEnabled = enabled);
  }

  /// "Что впереди": local scene summary from the latest detections.
  Future<void> describeAhead() => _executeVoiceCommand(VoiceCommand.describe);

  /// The last navigation phrase, for the screen: search result, turn, arrival.
  String navigationText = '';

  /// A place is being searched or a route built after a button press.
  bool navigationBusy = false;
  bool get guiding => _navigation.guiding;

  /// The place "Веди" goes to, or null before the first search.
  String? get navigationTarget {
    final target = _navigation.target;
    if (target == null) return null;
    return target.name.trim().isEmpty ? 'последнее место' : target.name.trim();
  }

  /// The navigation buttons run the same commands as the voice does.
  Future<void> findPlace(PlaceQuery place) =>
      _navigate(VoiceCommand.findPlace, place: place);
  Future<void> startRoute() => _navigate(VoiceCommand.startRoute);
  Future<void> stopRoute() => _navigate(VoiceCommand.stopRoute);

  Future<void> _navigate(VoiceCommand command, {PlaceQuery? place}) async {
    if (navigationBusy) return;
    _update(() => navigationBusy = true);
    String reply;
    try {
      reply = await _commandHandler.handleCommand(command, place: place);
    } catch (error) {
      debugPrint('Navigation failed: $error');
      reply = 'Ошибка навигации. Попробуйте ещё раз.';
    } finally {
      // Before the reply is spoken: it is long, and the route can already be
      // cancelled.
      _update(() => navigationBusy = false);
    }
    if (!_alive) return;
    lastVoiceReply = reply;
    _update(() => navigationText = reply);
    await _safetyTts.speakMessage(reply);
  }

  void cancelVoiceCommand() {
    _voiceRouter.cancel();
    unawaited(_vosk.cancel());
  }

  bool get lanPaired => _lan.paired;

  /// Saves a pairing code and/or connects to a typed address.
  Future<void> configureLan({String? code, String? address}) async {
    cancelEnvironmentDescription();
    await _lan.configure(code: code, address: address);
  }

  Future<void> refreshBetaMetadata() async {
    try {
      _beta.configure(await BetaPlatform().metadata());
    } catch (_) {}
  }

  void retryWake() {
    _wakeRetries = 0;
    _resumeWake();
  }

  /// The diagnostics page plays reference phrases aloud; keep the wake word
  /// detector off meanwhile so it does not trigger on them.
  Future<void> setDiagnosticsInstructionsVisible(bool visible) async {
    _wakeDiagnosticsSuspended = visible;
    if (visible) {
      _wakeResume?.cancel();
      await _wake.stop();
    } else {
      _resumeWake();
    }
  }

  // ======================================
  // CLEANUP
  // ======================================

  @override
  void dispose() {
    if (_disposed) return;
    _disposed = true;
    _lan.removeListener(_lanChanged);
    _cloud.removeListener(_cloudChanged);
    _dgis.removeListener(_cloudChanged);
    _lanDiscovery.cancel();
    _lan.dispose();
    _wakeRetry?.cancel();
    _wake.onActivation = null;
    _wake.onSignalMeasured = null;
    _wakeResume?.cancel();
    _wake.onChanged = null;
    _wake.onInferenceMeasured = null;
    unawaited(_wake.dispose());
    _vlm.onChanged = null;
    _vlm.onTrace = null;
    _safetyTts
      ..onTrack = null
      ..onSpeechTrace = null;
    cancelEnvironmentDescription();
    cancelReading();
    _vlm.dispose();
    _reader
      ..onChanged = null
      ..onTrace = null
      ..dispose();
    unawaited(_navigation.dispose());
    ++_session;
    running = false;
    _screenAwake.set(false);

    responseTimeout?.cancel();

    AndroidCameraCameraX.frameAdmission = null;
    AndroidCameraCameraX.frameSampling = null;
    AndroidCameraCameraX.frameProfile = null;
    AndroidCameraCameraX.analysisWidth = AndroidCameraCameraX.analysisHeight =
        0;
    _performance.dispose();
    _safetyTts.onSpeakingChanged = null;
    _safetyTts.deferAlert = null;
    _safetyTts.onSpeechStarted = null;
    _safetyTts.onLatencyMeasured = null;
    _safetyTts.onMessageStarted = null;
    _safetyTts.onAlertSpoken = null;
    unawaited(_stopGeoContext());
    _vosk.onStateChanged = null;
    _vosk.onMeasured = null;
    unawaited(_vosk.dispose());
    _vosk.onPartial = null;
    _voiceRouter.cancel();

    unawaited(subscription?.cancel());
    unawaited(socket?.sink.close());

    unawaited(cameraController?.dispose());

    _encoder.dispose();
    _reconnectTimer?.cancel();
    unawaited(_localYolo.dispose());

    unawaited(_safetyTts.dispose());
    _watchdog.dispose();
    _deviceHealth.dispose();
    _beta.dispose();
    testMode.dispose();

    super.dispose();
  }
}
