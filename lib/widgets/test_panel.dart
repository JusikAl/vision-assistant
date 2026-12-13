import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../core/safety_config.dart';
import '../services/geo_context/geo_zone_service.dart';
import '../services/test_session/saved_map_zones.dart';
import '../services/test_session/test_mode.dart';
import '../services/test_session/voice_command_log.dart';

/// Current zone in large type and the last spoken phrase, over the camera
/// picture: both are on every screenshot and screen recording.
class TestOverlay extends StatelessWidget {
  const TestOverlay({
    super.key,
    required this.zone,
    required this.running,
    required this.frameSeq,
    required this.mode,
    required this.phrase,
    this.zoneError,
  });
  final ZoneEstimate zone;
  final bool running;
  final int frameSeq;
  final String mode, phrase;
  final String? zoneError;

  static String title(ZoneEstimate zone) {
    final name = zone.zone.spoken;
    return '${name[0].toUpperCase()}${name.substring(1)}';
  }

  /// Why the zone is «Прочее», when it is not because nothing is near.
  static String? problem(ZoneEstimate zone, String? error) =>
      switch (zone.reason) {
        ZoneReason.map => null,
        ZoneReason.off => null,
        ZoneReason.noGps => 'нет GPS',
        ZoneReason.gpsStale => 'GPS давно не обновлялся',
        ZoneReason.gpsInaccurate => 'GPS неточный',
        ZoneReason.noData || ZoneReason.dataStale =>
          error != null && error.contains(SavedMapZones.outside)
              ? 'вне сохранённой карты'
              : 'нет данных карты',
      };

  @override
  Widget build(BuildContext context) {
    final trouble = problem(zone, zoneError);
    final accuracy = zone.accuracyM;
    final age = zone.fixAgeMs;
    return ExcludeSemantics(
      child: DefaultTextStyle(
        style: const TextStyle(
          color: Colors.white,
          fontSize: 12,
          fontFeatures: [FontFeature.tabularFigures()],
        ),
        child: Column(
          mainAxisAlignment: MainAxisAlignment.spaceBetween,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            ColoredBox(
              color: Colors.black54,
              child: Padding(
                padding: const EdgeInsets.all(6),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    FittedBox(
                      fit: BoxFit.scaleDown,
                      child: Text(
                        running ? title(zone) : 'Зона: после «Начать»',
                        style: TextStyle(
                          fontSize: 28,
                          fontWeight: FontWeight.bold,
                          color: trouble == null
                              ? Colors.white
                              : Colors.orangeAccent,
                        ),
                      ),
                    ),
                    if (running)
                      Text(
                        [
                          ?trouble,
                          if (accuracy != null) 'GPS ±${accuracy.round()} м',
                          if (age != null)
                            '${(age / 1000).toStringAsFixed(0)} с назад',
                          '#$frameSeq',
                          mode,
                        ].join(' · '),
                      ),
                  ],
                ),
              ),
            ),
            if (phrase.isNotEmpty)
              ColoredBox(
                color: Colors.black54,
                child: Padding(
                  padding: const EdgeInsets.all(6),
                  child: Text(
                    '«$phrase»',
                    maxLines: 4,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(fontSize: 15),
                  ),
                ),
              ),
          ],
        ),
      ),
    );
  }
}

/// Buttons of the field test: true zone, voice command marks, screenshot,
/// export. Shown only while the test mode is on.
class TestPanel extends StatefulWidget {
  const TestPanel({super.key, required this.mode, required this.running});
  final TestMode mode;
  final bool running;

  @override
  State<TestPanel> createState() => _TestPanelState();
}

class _TestPanelState extends State<TestPanel> {
  final _said = TextEditingController();

  /// Marked «Неверно», still waiting for what was really said.
  VoiceCommandRow? _wrong;
  VoiceCommandRow? _shown;
  bool _busy = false;

  static const _zones = [
    (GeoZone.crossing, 'Переход'),
    (GeoZone.stop, 'Остановка'),
    (GeoZone.entrance, 'Вход'),
    (GeoZone.roadway, 'Проезжая часть'),
    (GeoZone.other, 'Прочее'),
  ];

  /// Frequent commands, so that a walker does not have to type.
  static const _phrases = [
    'что впереди',
    'опиши окружение',
    'прочитай',
    'какой автобус',
    'начать',
    'стоп',
  ];

  TestMode get _mode => widget.mode;
  VoiceCommandRow? get _row => _wrong ?? _mode.toMark;

  @override
  void initState() {
    super.initState();
    _shown = _row;
    _mode.addListener(_rowChanged);
  }

  /// Another command: the typed text belonged to the previous one.
  void _rowChanged() {
    if (identical(_row, _shown)) return;
    _shown = _row;
    _said.clear();
  }

  @override
  void dispose() {
    _mode.removeListener(_rowChanged);
    _said.dispose();
    super.dispose();
  }

  void _tell(String text) {
    if (!mounted) return;
    ScaffoldMessenger.of(context)
      ..hideCurrentSnackBar()
      ..showSnackBar(
        SnackBar(content: Text(text), duration: const Duration(seconds: 2)),
      );
  }

  void _mark(VoiceCommandRow row, bool correct) {
    HapticFeedback.selectionClick();
    final said = _said.text;
    setState(() => _wrong = !correct && said.trim().isEmpty ? row : null);
    _mode.markVoice(row, correct: correct, said: said);
  }

  void _saveSaid(VoiceCommandRow row, String said) {
    FocusScope.of(context).unfocus();
    setState(() => _wrong = null);
    _mode.markVoice(row, correct: false, said: said);
  }

  Future<void> _screenshot() async {
    setState(() => _busy = true);
    // The previous message must not be in the picture.
    ScaffoldMessenger.of(context).removeCurrentSnackBar();
    await WidgetsBinding.instance.endOfFrame;
    final (saved, text) = await _mode.screenshot();
    if (!mounted) return;
    setState(() => _busy = false);
    _tell(saved ? 'Скриншот сохранён: $text' : text);
  }

  Future<void> _export() async {
    final names = await _mode.sessionNames();
    if (!mounted) return;
    if (names.isEmpty) {
      _tell('Записей пока нет');
      return;
    }
    final name = await showModalBottomSheet<String>(
      context: context,
      showDragHandle: true,
      builder: (context) => SafeArea(
        child: ListView(
          shrinkWrap: true,
          children: [
            const Padding(
              padding: EdgeInsets.fromLTRB(16, 0, 16, 8),
              child: Text(
                'Какую сессию отправить? В архиве ваш маршрут и снимки улицы '
                'с людьми: отправляйте его только себе.',
              ),
            ),
            for (final name in names)
              ListTile(
                title: Text(name),
                subtitle: name == _mode.session?.name
                    ? const Text('текущая')
                    : null,
                onTap: () => Navigator.of(context).pop(name),
              ),
          ],
        ),
      ),
    );
    if (name == null || !mounted) return;
    setState(() => _busy = true);
    _tell('Готовлю архив…');
    final error = await _mode.export(name);
    if (!mounted) return;
    setState(() => _busy = false);
    if (error != null) _tell(error);
  }

  Widget _voice() {
    final row = _row;
    if (row == null) return const SizedBox.shrink();
    final waiting = identical(row, _wrong);
    final heard = row.recognizedText.isEmpty
        ? 'ничего не распознано'
        : '«${row.recognizedText}»';
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Text('Команда ${row.id}: $heard → ${row.matchedCommand}'),
        if (!waiting)
          Row(
            children: [
              Expanded(
                child: FilledButton(
                  style: FilledButton.styleFrom(
                    minimumSize: const Size(0, 56),
                    backgroundColor: Colors.green.shade800,
                    foregroundColor: Colors.white,
                  ),
                  onPressed: () => _mark(row, true),
                  child: const Text(
                    'Распознано верно',
                    textAlign: TextAlign.center,
                  ),
                ),
              ),
              const SizedBox(width: 8),
              Expanded(
                child: FilledButton(
                  style: FilledButton.styleFrom(
                    minimumSize: const Size(0, 56),
                    backgroundColor: Colors.red.shade800,
                    foregroundColor: Colors.white,
                  ),
                  onPressed: () => _mark(row, false),
                  child: const Text('Неверно'),
                ),
              ),
            ],
          ),
        TextField(
          controller: _said,
          decoration: const InputDecoration(
            labelText: 'Что я сказал',
            isDense: true,
          ),
          onSubmitted: waiting ? (text) => _saveSaid(row, text) : null,
        ),
        if (waiting) ...[
          Wrap(
            spacing: 6,
            children: [
              for (final phrase in _phrases)
                ActionChip(
                  label: Text(phrase),
                  onPressed: () => _saveSaid(row, phrase),
                ),
            ],
          ),
          TextButton(
            onPressed: () => _saveSaid(row, _said.text),
            child: const Text('Готово'),
          ),
        ] else if (row.trigger == VoiceTrigger.wake)
          TextButton(
            onPressed: () => _mode.markFalseWake(row),
            child: const Text('Я не звал: сработало само'),
          ),
      ],
    );
  }

  @override
  Widget build(BuildContext context) {
    final session = _mode.session;
    final trouble = session == null ? _mode.problem : session.trouble;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        const Text('Я сейчас здесь (до следующего нажатия):'),
        Wrap(
          spacing: 6,
          children: [
            for (final (zone, label) in _zones)
              ChoiceChip(
                label: Text(label, style: const TextStyle(fontSize: 16)),
                padding: const EdgeInsets.all(10),
                showCheckmark: false,
                selected: _mode.lastMark == zone,
                onSelected: (_) {
                  HapticFeedback.mediumImpact();
                  _mode.markZone(zone);
                },
              ),
          ],
        ),
        _voice(),
        OutlinedButton(
          onPressed: () {
            HapticFeedback.mediumImpact();
            _mode.markMissedWake();
            _tell('Отмечено: «Эй, Нави» не сработало');
          },
          child: const Text('Сказал «Эй, Нави» — не сработало'),
        ),
        Row(
          children: [
            Expanded(
              child: OutlinedButton.icon(
                onPressed: _busy ? null : () => unawaited(_screenshot()),
                icon: const Icon(Icons.screenshot),
                label: const Text('Скриншот'),
              ),
            ),
            const SizedBox(width: 8),
            Expanded(
              child: OutlinedButton.icon(
                onPressed: _busy || widget.running
                    ? null
                    : () => unawaited(_export()),
                icon: const Icon(Icons.ios_share),
                label: const Text('Экспорт сессии'),
              ),
            ),
          ],
        ),
        Text(
          trouble != null
              ? 'Ошибка записи: $trouble'
              : session == null
              ? 'Запись начнётся с первым событием'
              : '${session.name} · кадров ${session.frameCount} · '
                    'снимков ${session.jpegSaved} · '
                    'отметок ${session.marks.rows} · '
                    'команд ${session.voice.rows.length}',
          textAlign: TextAlign.center,
          style: TextStyle(
            fontSize: 12,
            color: trouble != null ? Colors.orange : null,
          ),
        ),
        const Divider(),
      ],
    );
  }
}
