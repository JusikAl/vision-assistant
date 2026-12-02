import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:yolo_live_detection/widgets/lan_settings_dialog.dart';

void main() {
  testWidgets(
    'LAN dialog validates and releases its controller on route disposal',
    (tester) async {
      String? result;
      await tester.pumpWidget(
        MaterialApp(
          home: Builder(
            builder: (context) => TextButton(
              onPressed: () async {
                result = await showDialog<String>(
                  context: context,
                  builder: (_) => LanSettingsDialog(
                    address: Uri.parse('http://192.168.1.5:8000'),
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
      expect(
        tester.widget<TextField>(find.byType(TextField)).controller!.text,
        '192.168.1.5:8000',
      );
      await tester.enterText(find.byType(TextField), '8.8.8.8:8000');
      await tester.tap(find.text('Подключить'));
      await tester.pump();
      expect(find.textContaining('Введите адрес LAN-сервера'), findsOneWidget);
      await tester.enterText(find.byType(TextField), '192.168.1.6:8000');
      await tester.tap(find.text('Подключить'));
      await tester.pumpAndSettle();
      expect(result, '192.168.1.6:8000');
      expect(tester.takeException(), isNull);
    },
  );
}
