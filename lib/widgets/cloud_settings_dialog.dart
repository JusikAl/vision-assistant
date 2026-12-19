import 'package:flutter/material.dart';

import '../services/cloud_access.dart';

/// Device key for the cloud features. Pops the new key, "" to remove the
/// saved one, or null when nothing changes.
class CloudSettingsDialog extends StatefulWidget {
  const CloudSettingsDialog({super.key, required this.available, this.keyHint});

  /// The build knows the website address (NAVI_CLOUD_URL).
  final bool available;

  /// Start of the saved key, or null when there is none.
  final String? keyHint;

  @override
  State<CloudSettingsDialog> createState() => _CloudSettingsDialogState();
}

class _CloudSettingsDialogState extends State<CloudSettingsDialog> {
  final _input = TextEditingController();
  String? _validation;

  @override
  void dispose() {
    _input.dispose();
    super.dispose();
  }

  void _save() {
    final key = _input.text.trim();
    if (!CloudAccess.isDeviceKey(key)) {
      setState(
        () => _validation =
            'Ключ начинается с navi_ и выдаётся в профиле на сайте',
      );
      return;
    }
    Navigator.pop(context, key);
  }

  @override
  Widget build(BuildContext context) => AlertDialog(
    title: const Text('Облачные функции'),
    content: SingleChildScrollView(
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          const Text(
            'Подробное описание сцены (Claude) и поиск мест с пешеходными '
            'маршрутами (2ГИС) работают через сайт проекта. Снимок для описания '
            'уходит на сайт и в Anthropic, координаты — в 2ГИС. Надписи '
            'читаются на самом телефоне.',
          ),
          const SizedBox(height: 12),
          if (!widget.available)
            const Text(
              'В этой сборке адрес сайта не задан, облачные функции выключены. '
              'Работают сервер в локальной сети и чтение текста на телефоне.',
            )
          else ...[
            Text(
              widget.keyHint == null
                  ? 'Ключ устройства не введён.'
                  : 'Сохранён ключ ${widget.keyHint}',
            ),
            const SizedBox(height: 8),
            const Text(
              'Новый ключ создаётся в профиле на сайте, раздел «Ключи приложения».',
            ),
            TextField(
              controller: _input,
              autocorrect: false,
              enableSuggestions: false,
              keyboardType: TextInputType.visiblePassword,
              decoration: InputDecoration(
                labelText: 'Ключ устройства',
                hintText: 'navi_…',
                errorText: _validation,
              ),
              onSubmitted: (_) => _save(),
            ),
          ],
        ],
      ),
    ),
    actions: [
      TextButton(
        onPressed: () => Navigator.pop(context),
        child: Text(widget.available ? 'Отмена' : 'Закрыть'),
      ),
      if (widget.available && widget.keyHint != null)
        TextButton(
          onPressed: () => Navigator.pop(context, ''),
          child: const Text('Удалить ключ'),
        ),
      if (widget.available)
        TextButton(onPressed: _save, child: const Text('Сохранить')),
    ],
  );
}
