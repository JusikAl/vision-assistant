import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:navisense/widgets/lan_settings_dialog.dart';

void main() {
  testWidgets(
    'LAN dialog validates and releases its controller on route disposal',
    (tester) async {
      LanSettings? result;
      await tester.pumpWidget(
        MaterialApp(
          home: Builder(
            builder: (context) => TextButton(
              onPressed: () async {
                result = await showDialog<LanSettings>(
                  context: context,
                  builder: (_) => LanSettingsDialog(
                    address: Uri.parse('https://192.168.1.5:8000'),
                  ),
                );
              },
              child: const Text('Открыть'),
            ),
          ),
        ),
      );
      await tester.tap(find.text('Открыть'));
      await tester.pumpAndSettle();
      final code = find.widgetWithText(TextField, 'Код сопряжения');
      final address = find.widgetWithText(
        TextField,
        'Адрес сервера (необязательно)',
      );
      expect(
        tester.widget<TextField>(address).controller!.text,
        '192.168.1.5:8000',
      );
      await tester.tap(find.text('Подключить'));
      await tester.pump();
      expect(
        find.text('Введите код, который показывает сервер'),
        findsOneWidget,
      );
      await tester.enterText(code, 'abcd-efgh-jklm');
      await tester.enterText(address, '8.8.8.8:8000');
      await tester.tap(find.text('Подключить'));
      await tester.pump();
      expect(find.textContaining('Введите адрес LAN-сервера'), findsOneWidget);
      await tester.enterText(address, '192.168.1.6:8000');
      await tester.tap(find.text('Подключить'));
      await tester.pumpAndSettle();
      expect(result, (code: 'abcd-efgh-jklm', address: '192.168.1.6:8000'));
      expect(tester.takeException(), isNull);
    },
  );
}
