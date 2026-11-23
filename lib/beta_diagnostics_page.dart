import 'package:flutter/material.dart';

import 'beta_welcome.dart';
import 'services/beta_diagnostics.dart';
import 'services/voice_command_parser.dart';

const betaCommandLabels = <VoiceCommand, String>{
  VoiceCommand.start: 'Начать обнаружение',
  VoiceCommand.stop: 'Остановить обнаружение',
  VoiceCommand.describe: 'Что впереди',
  VoiceCommand.describeEnvironment: 'Описать окружение',
  VoiceCommand.repeat: 'Повторить',
  VoiceCommand.enableWarnings: 'Включить предупреждения',
  VoiceCommand.disableWarnings: 'Выключить предупреждения',
  VoiceCommand.help: 'Помощь',
  VoiceCommand.unknown: 'Команда не распознана',
};

class BetaDiagnosticsPage extends StatefulWidget {
  const BetaDiagnosticsPage({
    super.key,
    required this.diagnostics,
    this.platform,
    this.onRetry,
    this.onInstructionsVisibilityChanged,
  });
  final BetaDiagnostics diagnostics;
  final BetaPlatform? platform;
  final VoidCallback? onRetry;
  final Future<void> Function(bool visible)? onInstructionsVisibilityChanged;
  @override
  State<BetaDiagnosticsPage> createState() => _BetaDiagnosticsPageState();
}

class _BetaDiagnosticsPageState extends State<BetaDiagnosticsPage> {
  @override
  void dispose() {
    if (widget.diagnostics.trialActive) {
      widget.diagnostics.interruptTrial('navigation');
      widget.diagnostics.finishTrial();
    }
    super.dispose();
  }

  int selectedPhrase = 0;
  String condition = 'quiet', message = '';
  bool sharing = false;
  static const phrases = [
    ('Эй, Нави', 'hey_navi', VoiceCommand.unknown, true),
    ('Эй, Нави, что впереди', 'hey_navi', VoiceCommand.describe, true),
    (
      'Эй, Нави, опиши окружение',
      'hey_navi',
      VoiceCommand.describeEnvironment,
      true,
    ),
    ('Эй, Нави, начать', 'hey_navi', VoiceCommand.start, true),
    ('Эй, Нави, закончить', 'hey_navi', VoiceCommand.stop, true),
    ('Эй, Надя', 'hey_nadya', VoiceCommand.unknown, false),
    ('Эй, навигатор', 'hey_navigator', VoiceCommand.unknown, false),
    ('Эй, Нами', 'hey_nami', VoiceCommand.unknown, false),
    (
      'Обычная речь без ключевой фразы',
      'ordinary',
      VoiceCommand.unknown,
      false,
    ),
  ];
  static const conditions = {
    'quiet': 'Тихая комната',
    'conversation': 'Разговор других людей',
    'outdoor_safe': 'Безопасное место на улице',
    'near': 'Близко к микрофону',
    'far': 'Дальше от микрофона',
    'fast': 'Быстрая речь',
    'slow': 'Медленная речь',
    'unseen_speaker': 'Новый для обучения голос',
  };
  static const stateLabels = {
    'uninitialized': 'Не подготовлен',
    'loading': 'Подготовка',
    'loadingModel': 'Загрузка модели',
    'ready': 'Готов',
    'listening': 'Слушает',
    'processing': 'Обработка',
    'speaking': 'Озвучивание',
    'idle': 'Ожидание',
    'handoff': 'Передача команды',
    'cancelled': 'Отменён',
    'error': 'Ошибка',
    'disposed': 'Остановлен',
    'commandExecution': 'Выполнение команды',
    'offline': 'Автономный',
    'connected': 'Подключён к серверу',
    'stopped': 'Остановлен',
    'unavailable': 'Недоступен',
  };
  @override
  Widget build(BuildContext context) => Scaffold(
    appBar: AppBar(title: const Text('Диагностика беты')),
    body: ListenableBuilder(
      listenable: widget.diagnostics,
      builder: (context, _) {
        final model = widget.diagnostics;
        final data = model.snapshot;
        final app = data['app'] as Map;
        final device = data['device'] as Map;
        final metrics = data['metrics'] as Map;
        return ListView(
          padding: const EdgeInsets.all(16),
          children: [
            Text(
              'Версия: ${app['version_name'] ?? 'не определена'}, сборка ${app['version_code'] ?? '—'}',
            ),
            Text(
              'Android SDK: ${device['android_sdk'] ?? '—'}; ABI: ${(device['abis'] as List? ?? []).join(', ')}',
            ),
            for (final e in const {
              'oww': 'Голосовая активация',
              'vosk': 'Распознавание команды',
              'yolo': 'Обнаружение объектов',
              'tts': 'Синтез речи',
              'mode': 'Режим',
            }.entries)
              Text(
                '${e.value}: ${stateLabels[model.statuses[e.key]] ?? 'Не подготовлен'}',
              ),
            Text('Последняя команда: ${betaCommandLabels[model.lastCommand]}'),
            Text(
              'Отказы Vosk: неизвестный основной результат — ${model.counters['vosk_primary_unknown'] ?? 0}; противоречивые варианты — ${model.counters['vosk_alternatives_conflict'] ?? 0}',
            ),
            Text(
              'Последний пик OWW: ${((metrics['oww_score_peak'] as Map?)?['last'] as num?)?.toStringAsFixed(3) ?? '—'}; порог 0,88',
            ),
            Text(
              'Уровень микрофона: ${((metrics['microphone_rms'] as Map?)?['last'] as num?)?.toStringAsFixed(3) ?? '—'} (обобщённый RMS)',
            ),
            Text(
              'Распознавание после речи: ${_latency(metrics, 'vosk_after_speech_ms')}',
            ),
            Text(
              'Подтверждение → начало предупреждения: ${_latency(metrics, 'confirmation_to_tts_ms')}',
            ),
            Text(
              'Последняя команда → начало ответа: ${_latency(metrics, 'command_to_tts_ms')}',
            ),
            Text(
              'Технических ошибок в памяти: ${(data['errors'] as List).length}',
            ),
            TextButton(
              onPressed: widget.onRetry,
              child: const Text('Повторить подготовку голосовой активации'),
            ),
            const SizedBox(height: 16),
            const Text(
              'Отчёт содержит только технические состояния, счётчики и выбранные задания. Записи, кадры, свободная речь и координаты не включаются. Автоматической отправки нет.',
            ),
            const SizedBox(height: 8),
            FilledButton.icon(
              icon: const Icon(Icons.share),
              label: Text(
                sharing ? 'Открываю меню…' : 'Поделиться диагностикой',
              ),
              onPressed: sharing
                  ? null
                  : () async {
                      setState(() {
                        sharing = true;
                        message = '';
                      });
                      try {
                        await (widget.platform ?? BetaPlatform()).share(
                          model.exportJson(),
                        );
                        if (mounted) {
                          setState(
                            () => message = 'Меню отправки открыто. Выберите получателя или отмените.',
                          );
                        }
                      } catch (_) {
                        model.error('mode', 'share_failed');
                        if (mounted) {
                          setState(
                            () => message = 'Не удалось открыть меню отправки. Повторите попытку.',
                          );
                        }
                      } finally {
                        if (mounted) setState(() => sharing = false);
                      }
                    },
            ),
            if (message.isNotEmpty)
              Semantics(liveRegion: true, child: Text(message)),
            const Divider(height: 32),
            Semantics(
              header: true,
              child: Text(
                'Живые голосовые пробы',
                style: Theme.of(context).textTheme.titleLarge,
              ),
            ),
            const Text(
              'Участие добровольное. Начните попытку, произнесите выбранную фразу один раз и дождитесь ответа или тайм-аута. Затем завершите попытку. Аудио не сохраняется.',
            ),
            DropdownButtonFormField<int>(
              initialValue: selectedPhrase,
              isExpanded: true,
              decoration: const InputDecoration(labelText: 'Задание'),
              items: [
                for (var i = 0; i < phrases.length; i++)
                  DropdownMenuItem(
                    value: i,
                    child: Semantics(
                      excludeSemantics: true,
                      label: phrases[i].$2 == 'hey_navi'
                          ? 'Ключевая фраза${phrases[i].$3 == VoiceCommand.unknown ? '' : ', затем ${betaCommandLabels[phrases[i].$3]}'}'
                          : phrases[i].$1,
                      child: Text(phrases[i].$1),
                    ),
                  ),
              ],
              onChanged: model.trialActive
                  ? null
                  : (value) => setState(() => selectedPhrase = value!),
            ),
            DropdownButtonFormField<String>(
              initialValue: condition,
              isExpanded: true,
              decoration: const InputDecoration(labelText: 'Условия'),
              items: [
                for (final e in conditions.entries)
                  DropdownMenuItem(value: e.key, child: Text(e.value)),
              ],
              onChanged: model.trialActive
                  ? null
                  : (value) => setState(() => condition = value!),
            ),
            const SizedBox(height: 8),
            FilledButton(
              onPressed: model.trialActive
                  ? () => model.finishTrial()
                  : model.statuses['oww'] != 'listening'
                  ? null
                  : () {
                      final p = phrases[selectedPhrase];
                      model.beginTrial(
                        expectedWake: p.$4,
                        expectedCommand: p.$3,
                        condition: condition,
                        phrase: p.$2,
                      );
                    },
              child: Text(
                model.trialActive ? 'Завершить попытку' : 'Начать попытку',
              ),
            ),
            Text(
              'Завершено попыток: ${model.trials.length}; активаций: ${model.trials.where((t) => t['oww_result'] == 'hit').length}; '
              'пропусков: ${model.trials.where((t) => t['oww_result'] == 'miss').length}; '
              'ложных активаций: ${model.trials.where((t) => t['expected_wake'] == false).fold<int>(0, (sum, t) => sum + (t['activation_count'] as int))}.',
            ),
            const Text(
              'Время от нажатия до активации включает паузу перед речью. Это не акустическая задержка от конца фразы. Ошибки OWW и Vosk учитываются отдельно.',
            ),
            TextButton(
              onPressed: () async {
                await widget.onInstructionsVisibilityChanged?.call(true);
                if (!context.mounted) return;
                try {
                  await Navigator.of(context).push(
                    MaterialPageRoute<void>(
                      builder: (_) => BetaWelcomePage(
                        onAccept: () => Navigator.of(context).pop(),
                      ),
                    ),
                  );
                } finally {
                  await widget.onInstructionsVisibilityChanged?.call(false);
                }
              },
              child: const Text('Ограничения тестовой версии'),
            ),
          ],
        );
      },
    ),
  );
  String _latency(Map metrics, String key) {
    final metric = metrics[key] as Map?;
    return metric == null
        ? 'пока нет данных'
        : '${(metric['last'] as num).toStringAsFixed(0)} мс';
  }
}
