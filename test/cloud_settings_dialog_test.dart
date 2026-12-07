import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:navisense/widgets/cloud_settings_dialog.dart';

/// Opens [dialog]; the returned list receives what the dialog pops.
Future<List<String?>> _open(
  WidgetTester tester,
  CloudSettingsDialog dialog,
) async {
  final results = <String?>[];
  await tester.pumpWidget(
    MaterialApp(
      home: Builder(
        builder: (context) => TextButton(
          onPressed: () async => results.add(
            await showDialog<String>(context: context, builder: (_) => dialog),
          ),
          child: const Text('Открыть'),
        ),
      ),
    ),
  );
  await tester.tap(find.text('Открыть'));
  await tester.pumpAndSettle();
  return results;
}

void main() {
  const key = 'navi_abcdefghijklmnopqrstuvwxyz012345';

  testWidgets('the device key is checked before it is saved', (tester) async {
    final results = await _open(
      tester,
      const CloudSettingsDialog(available: true),
    );
    expect(find.textContaining('Anthropic'), findsOneWidget);
    await tester.enterText(find.byType(TextField), 'sk-ant-api-key');
    await tester.tap(find.text('Сохранить'));
    await tester.pump();
    expect(find.textContaining('начинается с navi_'), findsOneWidget);
    expect(results, isEmpty);
    await tester.enterText(find.byType(TextField), ' $key ');
    await tester.tap(find.text('Сохранить'));
    await tester.pumpAndSettle();
    expect(results, [key]);
    expect(tester.takeException(), isNull);
  });

  testWidgets('a saved key can be removed', (tester) async {
    final results = await _open(
      tester,
      const CloudSettingsDialog(available: true, keyHint: 'navi_abcd…'),
    );
    expect(find.text('Сохранён ключ navi_abcd…'), findsOneWidget);
    await tester.tap(find.text('Удалить ключ'));
    await tester.pumpAndSettle();
    expect(results, ['']);
  });

  testWidgets('without a website address there is nothing to enter', (
    tester,
  ) async {
    final results = await _open(
      tester,
      const CloudSettingsDialog(available: false),
    );
    expect(find.byType(TextField), findsNothing);
    expect(find.text('Сохранить'), findsNothing);
    await tester.tap(find.text('Закрыть'));
    await tester.pumpAndSettle();
    expect(results, [null]);
  });
}
