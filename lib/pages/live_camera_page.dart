import 'dart:async';

import 'package:camera/camera.dart';
import 'package:flutter/material.dart';

import '../core/detection.dart';
import '../services/beta_diagnostics.dart';
import '../services/live_detection_controller.dart';
import '../services/safety_tts_service.dart';
import '../services/text_reader.dart';
import '../services/vlm_service.dart';
import '../services/vosk_service.dart';
import '../services/wake_word_service.dart';
import '../widgets/cloud_settings_dialog.dart';
import '../widgets/lan_settings_dialog.dart';
import '../widgets/live_detection_painter.dart';
import '../widgets/navigation_sheet.dart';
import '../widgets/speech_speed_tile.dart';
import '../widgets/test_panel.dart';
import 'beta_diagnostics_page.dart';

/// Main screen. Rendering only: all logic lives in [LiveDetectionController].
class LiveCameraPage extends StatefulWidget {
  const LiveCameraPage({super.key});

  @override
  State<LiveCameraPage> createState() => LiveCameraPageState();
}

class LiveCameraPageState extends State<LiveCameraPage>
    with WidgetsBindingObserver {
  final LiveDetectionController _live = LiveDetectionController();

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _live.addListener(_onLiveChanged);
    _live.testMode.addListener(_onLiveChanged);
    _live.start();
  }

  void _onLiveChanged() {
    if (mounted) setState(() {});
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) =>
      _live.handleLifecycle(state);

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _live.removeListener(_onLiveChanged);
    _live.testMode.removeListener(_onLiveChanged);
    _live.dispose();
    super.dispose();
  }

  // ======================================
  // DEVICE-SMOKE API
  // tool/*.dart drive the page through GlobalKey<LiveCameraPageState>, so
  // the analyzer checks every call made there.
  // ======================================

  LiveDetectionController get live => _live;
  CameraController? get controller => _live.cameraController;
  bool get running => _live.running;
  String get status => _live.status;
  List<Detection> get detections => _live.detections;
  DateTime? get lastResult => _live.lastResult;
  double get fps => _live.fps;
  double get yoloMs => _live.yoloMs;
  double get processingMs => _live.processingMs;
  double get cameraToResultMs => _live.cameraToResultMs;
  double get offlinePreprocessMs => _live.offlinePreprocessMs;
  double get offlinePostprocessMs => _live.offlinePostprocessMs;
  bool get processingVoiceCommand => _live.processingVoiceCommand;
  Map<String, dynamic>? get lastVoiceAction => _live.lastVoiceAction;
  String get lastVoiceReply => _live.lastVoiceReply;
  BetaDiagnostics get betaDiagnostics => _live.betaDiagnostics;
  VlmService get diagnosticVlm => _live.diagnosticVlm;
  WakeWordService get diagnosticWake => _live.diagnosticWake;
  SafetyTtsService get diagnosticSpeech => _live.diagnosticSpeech;
  VoskService get diagnosticVosk => _live.diagnosticVosk;
  Future<void> startDetection() => _live.startDetection();
  Future<void> stopDetection({String? errorMessage}) =>
      _live.stopDetection(errorMessage: errorMessage);
  Future<String?> describeEnvironment() => _live.describeEnvironment();
  void cancelEnvironmentDescription() => _live.cancelEnvironmentDescription();
  Future<void> activateVoiceCommand({bool fromWake = false}) =>
      _live.activateVoiceCommand(fromWake: fromWake);
  Future<void> suspendCameraForDiagnostic() =>
      _live.suspendCameraForDiagnostic();
  Future<void> setWakeListeningForDiagnostics(bool enabled) =>
      _live.setWakeListeningForDiagnostics(enabled);

  // ======================================
  // NAVIGATION
  // ======================================

  Future<void> _openLanSettings() async {
    final value = await showDialog<LanSettings>(
      context: context,
      builder: (_) =>
          LanSettingsDialog(address: _live.lanAddress, paired: _live.lanPaired),
    );
    if (value == null || !mounted) return;
    try {
      await _live.configureLan(code: value.code, address: value.address);
    } on FormatException catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context)
            .showSnackBar(SnackBar(content: Text(e.message.toString())));
      }
    } catch (_) {
      // The phone refused to store the code. Without a message the screen
      // would only stay "UNPAIRED" and the code would look wrong.
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(content: Text('Не удалось сохранить код на телефоне')),
        );
      }
    }
  }

  Future<void> _openCloudSettings() async {
    final changes = await showDialog<CloudKeyChanges>(
      context: context,
      builder: (_) => CloudSettingsDialog(
        available: _live.cloudAvailable,
        keyHint: _live.cloudKeyHint,
        dgisKeyHint: _live.dgisKeyHint,
      ),
    );
    if (changes == null || !mounted) return;
    final messenger = ScaffoldMessenger.of(context);
    final (:dgis, :device) = changes;
    try {
      if (dgis != null) await _live.setDgisKey(dgis);
      if (device != null) await _live.setCloudKey(device);
      messenger.showSnackBar(
        SnackBar(
          content: Text(
            dgis == '' || device == '' ? 'Ключ удалён' : 'Ключ сохранён',
          ),
        ),
      );
    } catch (_) {
      messenger.showSnackBar(
        const SnackBar(content: Text('Не удалось сохранить ключ')),
      );
    }
  }

  Future<void> _openNavigation() async {
    final choice = await NavigationSheet.show(
      context,
      lastPlace: _live.navigationTarget,
    );
    if (choice == null || !mounted) return;
    final place = choice.place;
    await (place == null ? _live.startRoute() : _live.findPlace(place));
  }

  Future<void> _openBetaDiagnostics() async {
    await _live.refreshBetaMetadata();
    if (!mounted) return;
    unawaited(
      Navigator.of(context).push(
        MaterialPageRoute<void>(
          builder: (_) => BetaDiagnosticsPage(
            diagnostics: _live.betaDiagnostics,
            onRetry: _live.retryWake,
            onInstructionsVisibilityChanged:
                _live.setDiagnosticsInstructionsVisible,
          ),
        ),
      ),
    );
  }

  // ======================================
  // USER INTERFACE
  // ======================================

  Widget _buildCameraPreview(LiveDetectionController c) {
    final camera = c.cameraController;

    if (camera == null || !camera.value.isInitialized) {
      if (c.status.startsWith('Ошибка камеры')) {
        return Center(child: Text(c.status, textAlign: TextAlign.center));
      }

      return const Center(child: CircularProgressIndicator());
    }

    return Container(
      color: Colors.black,
      alignment: Alignment.center,
      child: Semantics(
        image: true,
        // A static summary; per-object details come from speech and the
        // "Что впереди" button, not from a label that changes every frame.
        label: c.running
            ? 'Изображение с камеры. Объектов в кадре: ${c.detections.length}'
            : 'Изображение с камеры',
        excludeSemantics: true,
        child: CameraPreview(
          camera,
          child: Stack(
            fit: StackFit.expand,
            children: [
              CustomPaint(
                painter: LiveDetectionPainter(
                  detections: c.detections,
                  imageWidth: c.imageWidth,
                  imageHeight: c.imageHeight,
                ),
              ),
              // Frame number and zone in screen recordings of the
              // experiment, to match each warning in the log to its frame.
              if (c.testMode.enabled)
                TestOverlay(
                  zone: c.zoneEstimate,
                  zoneError: c.zoneError,
                  running: c.running,
                  frameSeq: c.frameSeq,
                  mode: c.geoAdaptive ? 'geo' : 'uniform',
                  phrase: c.spokenPhrase,
                )
              else if (c.experimentLogActive)
                Positioned(
                  left: 8,
                  top: 8,
                  child: Container(
                    color: Colors.black54,
                    padding: const EdgeInsets.all(4),
                    child: Text(
                      '#${c.frameSeq} ${c.zoneEstimate.zone.name} '
                      '${c.geoAdaptive ? 'geo' : 'uniform'}',
                      style: const TextStyle(
                        color: Colors.white,
                        fontSize: 12,
                        fontFeatures: [FontFeature.tabularFigures()],
                      ),
                    ),
                  ),
                ),
            ],
          ),
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final c = _live;
    return Scaffold(
      appBar: AppBar(
        title: const Text('Навигационный помощник'),
        centerTitle: true,
        actions: [
          IconButton(
            tooltip: 'Настройки LAN-сервера',
            icon: const Icon(Icons.wifi),
            onPressed: _openLanSettings,
          ),
          IconButton(
            tooltip: 'Облачные функции',
            icon: Icon(
              c.mapsConfigured ? Icons.cloud_done_outlined : Icons.cloud_off,
            ),
            onPressed: _openCloudSettings,
          ),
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
            Expanded(child: _buildCameraPreview(c)),

            Flexible(
              // A larger picture for screenshots in the test mode.
              flex: c.testMode.enabled ? 1 : 2,
              child: SingleChildScrollView(
                child: Padding(
                  padding: const EdgeInsets.all(16),
                  child: Column(
                    children: [
                      if (c.testMode.enabled)
                        TestPanel(mode: c.testMode, running: c.running),

                      // Start/stop, mode switches and errors are announced by
                      // TalkBack without the user having to find this text.
                      Semantics(
                        liveRegion: true,
                        child: Text(
                          'Состояние: ${c.status}',
                          textAlign: TextAlign.center,
                        ),
                      ),
                      Text('Локальная модель: ${c.offlineModelStatus}'),
                      Text(c.lanLabel, textAlign: TextAlign.center),
                      if (c.voiceEnabled && !c.ttsReady)
                        Text(
                          c.ttsError == null
                              ? 'Подготовка голоса…'
                              : 'Голосовые предупреждения недоступны. Проверьте '
                                    'русский офлайн-голос в настройках синтеза речи Android.',
                          textAlign: TextAlign.center,
                          style: const TextStyle(color: Colors.orange),
                        ),

                      Text(
                        c.isOffline
                            ? 'Автономный режим · Расстояние недоступно'
                            : c.isConnected
                            ? 'Подключено к серверу'
                            : 'Обнаружение не запущено',
                        textAlign: TextAlign.center,
                        style: TextStyle(
                          fontWeight: FontWeight.bold,
                          color: c.isOffline ? Colors.orange : null,
                        ),
                      ),

                      // Technical metrics are for sighted testers; TalkBack
                      // users would have to swipe through numbers that change
                      // every frame, so they are hidden from accessibility.
                      ExcludeSemantics(
                        child: Column(
                          children: [
                            Text(
                              'VLM-сервер: ${c.lanAddress?.authority ?? 'автообнаружение'}',
                              textAlign: TextAlign.center,
                              style: const TextStyle(fontSize: 11),
                            ),

                            const SizedBox(height: 8),

                            Text(
                              'Объектов: ${c.detections.length} | '
                              'Кадров в секунду: ${c.fps.toStringAsFixed(1)}',
                            ),

                            const SizedBox(height: 4),

                            Text(
                              c.isOffline
                                  ? 'Локальная обработка: ${c.processingMs.toStringAsFixed(0)} мс | '
                                        'Подготовка: ${c.offlinePreprocessMs.toStringAsFixed(0)} мс | '
                                        'YOLO: ${c.yoloMs.toStringAsFixed(0)} мс | '
                                        'Результат: ${c.offlinePostprocessMs.toStringAsFixed(0)} мс'
                                  : 'Сервер: ${c.processingMs.toStringAsFixed(0)} мс | '
                                        'YOLO: ${c.yoloMs.toStringAsFixed(0)} мс | '
                                        'Глубина: ${c.depthEnabled ? '${c.depthMs.toStringAsFixed(0)} мс' : 'выключена'}',
                              textAlign: TextAlign.center,
                            ),

                            if (c.imageWidth > 0 && c.imageHeight > 0) ...[
                              const SizedBox(height: 4),

                              Text(
                                'Кадр: '
                                '${c.imageWidth} x ${c.imageHeight}',
                              ),
                            ],
                          ],
                        ),
                      ),

                      const SizedBox(height: 8),

                      SwitchListTile(
                        contentPadding: EdgeInsets.zero,
                        title: const Text('OFFLINE_ONLY · Без ПК-сервера'),
                        subtitle: Text(
                          c.offlineOnly
                              ? 'ПК-сервер не используется. Интернет нужен только для карт'
                                    '${c.cloudDescription ? ' и облачного описания' : ''}.'
                              : 'YOLO работает на телефоне. VLM доступна по Wi-Fi.',
                        ),
                        value: c.offlineOnly,
                        onChanged:
                            c.offlineOnlyLocked ||
                                c.running ||
                                c.starting ||
                                c.stopping
                            ? null
                            : c.setOfflineOnly,
                      ),

                      SwitchListTile(
                        contentPadding: EdgeInsets.zero,
                        title: const Text('Голосовые предупреждения'),
                        subtitle: Text(
                          c.voiceEnabled
                              ? 'Предупреждать об обнаруженных объектах'
                              : 'Выключены. После перезапуска приложения '
                                    'включатся снова',
                        ),
                        secondary: const Icon(Icons.record_voice_over),
                        value: c.voiceEnabled,
                        onChanged: c.setVoiceEnabled,
                      ),

                      SwitchListTile(
                        contentPadding: EdgeInsets.zero,
                        title: const Text('Краткие предупреждения'),
                        subtitle: Text(
                          c.briefWarnings
                              ? 'Говорить «препятствие» или «транспорт». '
                                    'Лестницу, люк, человека и собаку — '
                                    'по названию'
                              : 'Называть каждый объект',
                        ),
                        secondary: const Icon(Icons.short_text),
                        value: c.briefWarnings,
                        onChanged: c.setBriefWarnings,
                      ),

                      SwitchListTile(
                        contentPadding: EdgeInsets.zero,
                        title: const Text('Вибрация'),
                        subtitle: const Text(
                          'Дублировать важные предупреждения вибрацией',
                        ),
                        secondary: const Icon(Icons.vibration),
                        value: c.hapticsEnabled,
                        onChanged: c.setHapticsEnabled,
                      ),

                      SpeechSpeedTile(
                        value: c.speechSpeed,
                        onChanged: c.setSpeechSpeed,
                      ),

                      _DeveloperSettings(controller: c),

                      if (c.systemWarning.isNotEmpty)
                        Semantics(
                          liveRegion: true,
                          child: Container(
                            margin: const EdgeInsets.symmetric(vertical: 6),
                            padding: const EdgeInsets.all(10),
                            decoration: BoxDecoration(
                              color: Colors.red.shade800,
                              borderRadius: BorderRadius.circular(8),
                            ),
                            child: Text(
                              c.systemWarning,
                              textAlign: TextAlign.center,
                              style: const TextStyle(
                                color: Colors.white,
                                fontSize: 16,
                                fontWeight: FontWeight.bold,
                              ),
                            ),
                          ),
                        ),

                      if (c.deviceHealthText.isNotEmpty)
                        Text(
                          c.deviceHealthText,
                          textAlign: TextAlign.center,
                          style: const TextStyle(fontSize: 12),
                        ),

                      if (c.running)
                        Padding(
                          padding: const EdgeInsets.symmetric(vertical: 6),
                          child: Row(
                            children: [
                              Expanded(
                                child: OutlinedButton(
                                  onPressed: c.markMissedObstacle,
                                  child: const Text(
                                    'Пропущено препятствие',
                                    textAlign: TextAlign.center,
                                  ),
                                ),
                              ),
                              const SizedBox(width: 8),
                              Expanded(
                                child: OutlinedButton(
                                  onPressed: c.markFalseAlarm,
                                  child: const Text(
                                    'Ложная тревога',
                                    textAlign: TextAlign.center,
                                  ),
                                ),
                              ),
                            ],
                          ),
                        ),

                      if (c.lastSafetyWarning.isNotEmpty)
                        Padding(
                          padding: const EdgeInsets.symmetric(vertical: 6),
                          child: Text(
                            c.lastSafetyWarning,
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
                        c.speechOwnsAudio
                            ? 'Озвучивание'
                            : switch (c.voskState) {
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
                                  c.wakeEnabled
                                      ? 'Голосовые команды: начать, закончить, что впереди, прочитай, какой автобус, опиши окружение'
                                      : c.voiceActionsAccepted
                                      ? 'Нажмите микрофон: начать, закончить, что впереди, прочитай, какой автобус, опиши окружение'
                                      : 'Голос в режиме проверки. Для управления используйте кнопки.',
                              },
                        textAlign: TextAlign.center,
                        style: const TextStyle(fontWeight: FontWeight.w500),
                      ),

                      const SizedBox(height: 8),

                      if (c.recognizedVoiceText.isNotEmpty)
                        Padding(
                          padding: const EdgeInsets.symmetric(vertical: 4),
                          child: Text(
                            c.recognizedVoiceText,
                            maxLines: 3,
                            textAlign: TextAlign.center,
                          ),
                        ),

                      const SizedBox(height: 8),

                      if (c.wakeEnabled)
                        Semantics(
                          excludeSemantics: true,
                          label:
                              c.wakeError ??
                              (c.wakeListening
                                  ? 'Голосовая активация готова. Можно произнести ключевую фразу.'
                                  : 'Подготовка голосовой активации'),
                          child: Text(
                            c.wakeError ??
                                (c.wakeListening
                                    ? 'Скажите «Эй, Нави», затем команду'
                                    : 'Подготовка активации голосом…'),
                            textAlign: TextAlign.center,
                          ),
                        ),

                      OutlinedButton.icon(
                        onPressed: () =>
                            c.activateVoiceCommand(fromWake: false),
                        icon: const Icon(Icons.mic),
                        label: Text(
                          c.processingVoiceCommand
                              ? 'Завершить / отменить'
                              : c.voiceActionsAccepted
                              ? 'Голосовая команда'
                              : 'Проверить голос (без действий)',
                        ),
                      ),

                      if (c.vlm.statusText.isNotEmpty)
                        Semantics(
                          liveRegion:
                              c.vlm.state == VlmState.capturing ||
                              c.vlm.state == VlmState.processing,
                          child: Text(
                            c.vlm.statusText,
                            textAlign: TextAlign.center,
                          ),
                        ),

                      if (c.reader.statusText.isNotEmpty)
                        Semantics(
                          liveRegion:
                              c.reader.state == ReadingState.capturing ||
                              c.reader.state == ReadingState.reading,
                          child: Text(
                            c.reader.statusText,
                            textAlign: TextAlign.center,
                          ),
                        ),

                      // Not a live region: the same phrase is spoken.
                      if (c.navigationText.isNotEmpty)
                        Text(c.navigationText, textAlign: TextAlign.center),

                      if (c.processingVoiceCommand)
                        TextButton(
                          onPressed: c.cancelVoiceCommand,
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
                  if (c.vlmCameraMessage.isNotEmpty)
                    Semantics(
                      liveRegion: true,
                      child: Text(
                        c.vlmCameraMessage,
                        textAlign: TextAlign.center,
                        maxLines: 2,
                      ),
                    ),
                  Row(
                    children: [
                      Expanded(
                        child: OutlinedButton.icon(
                          onPressed: c.describeAhead,
                          icon: const Icon(Icons.volume_up),
                          label: const Text(
                            'Что впереди',
                            textAlign: TextAlign.center,
                          ),
                        ),
                      ),
                      const SizedBox(width: 8),
                      Expanded(
                        child: OutlinedButton.icon(
                          onPressed: c.navigationBusy
                              ? null
                              : c.guiding
                              ? c.stopRoute
                              : _openNavigation,
                          icon: Icon(
                            c.guiding ? Icons.close : Icons.navigation_outlined,
                          ),
                          label: Text(
                            c.navigationBusy
                                ? 'Ищу…'
                                : c.guiding
                                ? 'Отменить маршрут'
                                : 'Куда идти',
                            textAlign: TextAlign.center,
                          ),
                        ),
                      ),
                    ],
                  ),
                  FilledButton.icon(
                    onPressed: c.vlm.isBusy
                        ? null
                        : () => c.describeEnvironment(),
                    icon: const Icon(Icons.image_search),
                    label: Text(
                      c.vlm.isBusy
                          ? (c.vlm.state == VlmState.speaking
                                ? 'Озвучиваю описание'
                                : 'Анализирую изображение')
                          : 'Описать окружение',
                    ),
                  ),
                  // Always there: reading needs neither the connection nor the
                  // description to finish, and a new press starts it again.
                  Row(
                    children: [
                      Expanded(
                        child: OutlinedButton.icon(
                          onPressed: c.cameraReady ? c.readText : null,
                          icon: const Icon(Icons.text_fields),
                          label: const Text(
                            'Прочитать текст',
                            textAlign: TextAlign.center,
                          ),
                        ),
                      ),
                      const SizedBox(width: 8),
                      Expanded(
                        child: OutlinedButton.icon(
                          onPressed: c.cameraReady ? c.whichBus : null,
                          icon: const Icon(Icons.directions_bus),
                          label: const Text(
                            'Какой автобус',
                            textAlign: TextAlign.center,
                          ),
                        ),
                      ),
                    ],
                  ),
                  if (c.vlm.isBusy)
                    TextButton(
                      onPressed: c.cancelEnvironmentDescription,
                      child: const Text('Отменить описание'),
                    ),
                  if (c.reader.isBusy)
                    TextButton(
                      onPressed: c.cancelReading,
                      child: const Text('Отменить чтение'),
                    ),
                  const SizedBox(height: 4),
                  SizedBox(
                    width: double.infinity,
                    child: ElevatedButton.icon(
                      onPressed: !c.cameraReady || c.stopping || c.starting
                          ? null
                          : c.running
                          ? () => c.stopDetection()
                          : c.startDetection,
                      icon: Icon(c.running ? Icons.stop : Icons.play_arrow),
                      label: Text(
                        c.running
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
}

/// Experiment switches for the geo-context study (block 2 of the SIST2027
/// plan). Both are fixed for one Start..Stop, so a log has a single mode.
class _DeveloperSettings extends StatelessWidget {
  const _DeveloperSettings({required this.controller});
  final LiveDetectionController controller;

  @override
  Widget build(BuildContext context) {
    final c = controller;
    final locked = c.running || c.starting || c.stopping;
    final zone = c.zoneEstimate;
    return ExpansionTile(
      tilePadding: EdgeInsets.zero,
      leading: const Icon(Icons.developer_mode),
      title: const Text('Для разработчика'),
      subtitle: Text(c.geoAdaptive ? 'Порог: геоадаптивный' : 'Порог: единый'),
      children: [
        SwitchListTile(
          contentPadding: EdgeInsets.zero,
          title: const Text('Геоадаптивный порог'),
          subtitle: const Text(
            'У проезжей части, переходов, остановок и входов порог '
            'опасных классов ниже на 0,10. Без GPS или сети — единый.',
          ),
          value: c.geoAdaptive,
          onChanged: locked ? null : c.setGeoAdaptive,
        ),
        SwitchListTile(
          contentPadding: EdgeInsets.zero,
          title: const Text('Журнал эксперимента'),
          subtitle: Text(
            c.experimentLogPath == null
                ? 'Каждый кадр, зона и предупреждения в JSONL. '
                      'Включает GPS на время обнаружения.'
                : 'Файл: ${c.experimentLogPath}',
          ),
          value: c.experimentLog,
          onChanged: locked ? null : c.setExperimentLog,
        ),
        SwitchListTile(
          contentPadding: EdgeInsets.zero,
          title: const Text('Тестовый режим'),
          subtitle: Text(
            c.testMode.problem ??
                'Запись теста в папку session_… : голосовые команды, кадры, '
                    'GPS, отметки, каждый пятый кадр снимком. '
                    'На предупреждения не влияет.',
          ),
          value: c.testMode.enabled,
          onChanged: locked ? null : c.testMode.setEnabled,
        ),
        if (c.running && (c.geoAdaptive || c.experimentLog))
          ExcludeSemantics(
            child: Text(
              'Зона: ${zone.zone.spoken} (${zone.reason.name})'
              '${zone.accuracyM == null ? '' : ', GPS ±${zone.accuracyM!.round()} м'}'
              ' · кадр #${c.frameSeq}',
              style: const TextStyle(fontSize: 12),
            ),
          ),
      ],
    );
  }
}
