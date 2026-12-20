import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:navisense/widgets/cloud_settings_dialog.dart';

/// Opens [dialog]; the returned list receives what the dialog pops.
Future<List<CloudKeyChanges?>> _open(
  WidgetTester tester,
  CloudSettingsDialog dialog,
) async {
  final results = <CloudKeyChanges?>[];
  await tester.pumpWidget(
    MaterialApp(
      home: Builder(
        builder: (context) => TextButton(
          onPressed: () async => results.add(
            await showDialog<CloudKeyChanges>(
              context: context,
              builder: (_) => dialog,
            ),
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

Future<void> _press(WidgetTester tester, String text) async {
  await tester.ensureVisible(find.text(text));
  await tester.tap(find.text(text));
  await tester.pumpAndSettle();
}

void main() {
  const device = 'navi_abcdefghijklmnopqrstuvwxyz012345';
  const dgis = '01234567-89ab-cdef-0123-456789abcdef';
  final dgisField = find.widgetWithText(TextField, 'Ключ 2ГИС');
  final deviceField = find.widgetWithText(TextField, 'Ключ устройства');

  testWidgets('the 2GIS key is entered in a build without a website', (
    tester,
  ) async {
    final results = await _open(
      tester,
      const CloudSettingsDialog(available: false),
    );
    expect(find.text('Ключ 2ГИС не введён.'), findsOneWidget);
    expect(deviceField, findsNothing);
    await _press(tester, 'Сохранить');
    expect(find.text('Введите ключ'), findsOneWidget);
    await tester.enterText(dgisField, device);
    await _press(tester, 'Сохранить');
    expect(find.textContaining('Это не ключ 2ГИС'), findsOneWidget);
    expect(results, isEmpty);
    await tester.enterText(dgisField, ' $dgis ');
    await _press(tester, 'Сохранить');
    expect(results, [(dgis: dgis, device: null)]);
    expect(tester.takeException(), isNull);
  });

  testWidgets('the device key is checked before it is saved', (tester) async {
    final results = await _open(
      tester,
      const CloudSettingsDialog(available: true),
    );
    expect(find.textContaining('Anthropic'), findsOneWidget);
    await tester.enterText(deviceField, 'sk-ant-api-key');
    await _press(tester, 'Сохранить');
    expect(find.textContaining('начинается с navi_'), findsOneWidget);
    expect(results, isEmpty);
    await tester.enterText(deviceField, ' $device ');
    await _press(tester, 'Сохранить');
    expect(results, [(dgis: null, device: device)]);
    expect(tester.takeException(), isNull);
  });

  testWidgets('each saved key is removed on its own', (tester) async {
    const dialog = CloudSettingsDialog(
      available: true,
      keyHint: 'navi_abcd…',
      dgisKeyHint: '0123…',
    );
    var results = await _open(tester, dialog);
    expect(find.text('Сохранён ключ navi_abcd…'), findsOneWidget);
    expect(find.text('Сохранён ключ 2ГИС 0123…'), findsOneWidget);
    await _press(tester, 'Удалить ключ 2ГИС');
    expect(results, [(dgis: '', device: null)]);
    results = await _open(tester, dialog);
    await _press(tester, 'Удалить ключ устройства');
    expect(results, [(dgis: null, device: '')]);
  });

  testWidgets('cancel changes nothing', (tester) async {
    final results = await _open(
      tester,
      const CloudSettingsDialog(available: false, dgisKeyHint: '0123…'),
    );
    await tester.enterText(dgisField, dgis);
    await _press(tester, 'Отмена');
    expect(results, [null]);
  });

  testWidgets('a small screen with large text has no overflow', (tester) async {
    tester.view.physicalSize = const Size(720, 1280);
    tester.view.devicePixelRatio = 2;
    tester.platformDispatcher.textScaleFactorTestValue = 2;
    addTearDown(tester.view.reset);
    addTearDown(tester.platformDispatcher.clearTextScaleFactorTestValue);
    await _open(
      tester,
      const CloudSettingsDialog(
        available: true,
        keyHint: 'navi_abcd…',
        dgisKeyHint: '0123…',
      ),
    );
    expect(tester.takeException(), isNull);
  });
}
