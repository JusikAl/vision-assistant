import 'package:flutter/material.dart';

import '../services/cloud_access.dart';
import '../services/navigation/dgis_access.dart';

/// What the dialog pops for each key: the new key, "" to remove the saved
/// one, null to leave it as it is.
typedef CloudKeyChanges = ({String? dgis, String? device});

/// Keys for the functions that need the internet: the user's own 2GIS key
/// (places and routes straight from the phone) and the website device key
/// (Claude descriptions). Pops [CloudKeyChanges], or null when cancelled.
class CloudSettingsDialog extends StatefulWidget {
  const CloudSettingsDialog({
    super.key,
    required this.available,
    this.keyHint,
    this.dgisKeyHint,
  });

  /// The build knows the website address (NAVI_CLOUD_URL).
  final bool available;

  /// Start of each saved key, or null when there is none.
  final String? keyHint, dgisKeyHint;

  @override
  State<CloudSettingsDialog> createState() => _CloudSettingsDialogState();
}

class _CloudSettingsDialogState extends State<CloudSettingsDialog> {
  final _dgis = TextEditingController(), _device = TextEditingController();
  String? _dgisError, _deviceError;

  @override
  void dispose() {
    _dgis.dispose();
    _device.dispose();
    super.dispose();
  }

  void _save() {
    final dgis = _dgis.text.trim(), device = _device.text.trim();
    setState(() {
      _dgisError = dgis.isEmpty && device.isEmpty
          ? 'Введите ключ'
          : dgis.isEmpty || DgisAccess.isDgisKey(dgis)
          ? null
          : DgisAccess.invalidKey;
      _deviceError = device.isEmpty || CloudAccess.isDeviceKey(device)
          ? null
          : 'Ключ начинается с navi_ и выдаётся в профиле на сайте';
    });
    if (_dgisError != null || _deviceError != null) return;
    _pop(
      dgis: dgis.isEmpty ? null : dgis,
      device: device.isEmpty ? null : device,
    );
  }

  void _pop({String? dgis, String? device}) =>
      Navigator.pop<CloudKeyChanges>(context, (dgis: dgis, device: device));

  Widget _heading(String text) => Semantics(
    header: true,
    child: Text(text, style: Theme.of(context).textTheme.titleMedium),
  );

  Widget _keyField(
    TextEditingController controller, {
    required String label,
    required String? error,
    String? hint,
  }) => TextField(
    controller: controller,
    autocorrect: false,
    enableSuggestions: false,
    keyboardType: TextInputType.visiblePassword,
    decoration: InputDecoration(
      labelText: label,
      hintText: hint,
      errorText: error,
      errorMaxLines: 3,
    ),
    onSubmitted: (_) => _save(),
  );

  @override
  Widget build(BuildContext context) => AlertDialog(
    title: const Text('Облачные функции'),
    content: SingleChildScrollView(
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          _heading('Поиск мест и маршруты (2ГИС)'),
          const SizedBox(height: 4),
          const Text(
            'С вашим ключом 2ГИС телефон сам обращается к 2ГИС, сайт не нужен. '
            'В 2ГИС уходят координаты и название места. Ключ хранится только '
            'на этом телефоне, его выдают в личном кабинете 2ГИС.',
          ),
          const SizedBox(height: 8),
          Text(
            widget.dgisKeyHint == null
                ? 'Ключ 2ГИС не введён.'
                : 'Сохранён ключ 2ГИС ${widget.dgisKeyHint}',
          ),
          _keyField(_dgis, label: 'Ключ 2ГИС', error: _dgisError),
          if (widget.dgisKeyHint != null)
            TextButton(
              onPressed: () => _pop(dgis: ''),
              child: const Text('Удалить ключ 2ГИС'),
            ),
          const SizedBox(height: 20),
          _heading('Описание сцены (Claude)'),
          const SizedBox(height: 4),
          if (!widget.available)
            const Text(
              'Работает через сайт проекта, а в этой сборке его адрес не задан. '
              'Описание даёт сервер в локальной сети. Надписи читаются на '
              'самом телефоне.',
            )
          else ...[
            const Text(
              'Работает через сайт проекта: снимок уходит на сайт и в '
              'Anthropic. Без ключа 2ГИС через сайт идут и поиск мест с '
              'маршрутами. Надписи читаются на самом телефоне.',
            ),
            const SizedBox(height: 8),
            Text(
              widget.keyHint == null
                  ? 'Ключ устройства не введён.'
                  : 'Сохранён ключ ${widget.keyHint}',
            ),
            const SizedBox(height: 8),
            const Text(
              'Новый ключ создаётся в профиле на сайте, раздел «Ключи приложения».',
            ),
            _keyField(
              _device,
              label: 'Ключ устройства',
              hint: 'navi_…',
              error: _deviceError,
            ),
            if (widget.keyHint != null)
              TextButton(
                onPressed: () => _pop(device: ''),
                child: const Text('Удалить ключ устройства'),
              ),
          ],
        ],
      ),
    ),
    actions: [
      TextButton(
        onPressed: () => Navigator.pop(context),
        child: const Text('Отмена'),
      ),
      TextButton(onPressed: _save, child: const Text('Сохранить')),
    ],
  );
}
