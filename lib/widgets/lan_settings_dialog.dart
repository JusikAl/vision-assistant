import 'package:flutter/material.dart';

import '../services/lan_connection_service.dart';
import '../services/tls_pinning.dart';

/// What the user entered; a null field keeps the current value.
typedef LanSettings = ({String? code, String? address});

class LanSettingsDialog extends StatefulWidget {
  const LanSettingsDialog({super.key, this.address, this.paired = false});
  final Uri? address;

  /// A pairing code is already saved, so the code field may stay empty.
  final bool paired;

  @override
  State<LanSettingsDialog> createState() => _LanSettingsDialogState();
}

class _LanSettingsDialogState extends State<LanSettingsDialog> {
  final _code = TextEditingController();
  late final _address = TextEditingController(
    text: widget.address?.authority ?? '',
  );
  String? _codeError, _addressError;

  @override
  void dispose() {
    _code.dispose();
    _address.dispose();
    super.dispose();
  }

  void _submit() {
    final code = _code.text.trim();
    final address = _address.text.trim();
    String? codeError, addressError;
    if (code.isEmpty && !widget.paired) {
      codeError = 'Введите код, который показывает сервер';
    } else if (code.isNotEmpty && normalizePairingCode(code) == null) {
      codeError = '12 букв и цифр, например ABCD-EFGH-JKLM';
    }
    if (address.isNotEmpty) {
      try {
        parseLanAddress(address);
      } on FormatException catch (e) {
        addressError = e.message.toString();
      }
    }
    if (codeError != null || addressError != null) {
      setState(() {
        _codeError = codeError;
        _addressError = addressError;
      });
      return;
    }
    final unchangedAddress =
        address.isEmpty || address == widget.address?.authority;
    Navigator.pop<LanSettings>(context, (
      code: code.isEmpty ? null : code,
      address: unchangedAddress ? null : address,
    ));
  }

  @override
  Widget build(BuildContext context) => AlertDialog(
    title: const Text('Сервер в локальной сети'),
    content: SingleChildScrollView(
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          const Text(
            'Телефон и ноутбук должны быть в одной Wi-Fi-сети. Связь шифруется, '
            'а код сопряжения не даёт чужому компьютеру выдать себя за сервер. '
            'Код печатает start_server.ps1 при запуске.',
          ),
          TextField(
            controller: _code,
            autocorrect: false,
            enableSuggestions: false,
            textCapitalization: TextCapitalization.characters,
            decoration: InputDecoration(
              labelText: 'Код сопряжения',
              hintText: widget.paired
                  ? 'Сохранён. Введите новый, чтобы заменить'
                  : 'ABCD-EFGH-JKLM',
              errorText: _codeError,
            ),
          ),
          TextField(
            controller: _address,
            keyboardType: TextInputType.url,
            decoration: InputDecoration(
              labelText: 'Адрес сервера (необязательно)',
              hintText: '192.168.1.5:8000 — пусто: найти автоматически',
              errorText: _addressError,
            ),
          ),
        ],
      ),
    ),
    actions: [
      TextButton(
        onPressed: () => Navigator.pop(context),
        child: const Text('Отмена'),
      ),
      TextButton(onPressed: _submit, child: const Text('Подключить')),
    ],
  );
}
