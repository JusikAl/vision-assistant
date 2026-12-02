import 'package:flutter/material.dart';

import '../services/lan_connection_service.dart';

class LanSettingsDialog extends StatefulWidget {
  const LanSettingsDialog({super.key, this.address});
  final Uri? address;

  @override
  State<LanSettingsDialog> createState() => _LanSettingsDialogState();
}

class _LanSettingsDialogState extends State<LanSettingsDialog> {
  late final _input = TextEditingController(
    text: widget.address?.authority ?? '',
  );
  String? _validation;

  @override
  void dispose() {
    _input.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => AlertDialog(
    title: const Text('Сервер в локальной сети'),
    content: Column(
      mainAxisSize: MainAxisSize.min,
      children: [
        const Text(
          'Телефон и ноутбук должны быть в одной доверенной Wi-Fi-сети. Изображения передаются по HTTP без шифрования.',
        ),
        TextField(
          controller: _input,
          keyboardType: TextInputType.url,
          decoration: InputDecoration(
            labelText: 'Адрес сервера (IP:порт)',
            hintText: 'https://192.168.1.5:8000',
            errorText: _validation,
          ),
        ),
      ],
    ),
    actions: [
      TextButton(
        onPressed: () => Navigator.pop(context),
        child: const Text('Отмена'),
      ),
      TextButton(
        onPressed: () {
          try {
            parseLanAddress(_input.text);
            Navigator.pop(context, _input.text);
          } on FormatException catch (e) {
            setState(() => _validation = e.message.toString());
          }
        },
        child: const Text('Подключить'),
      ),
    ],
  );
}
