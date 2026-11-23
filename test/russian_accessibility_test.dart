import 'package:flutter/material.dart';
import 'package:flutter_localizations/flutter_localizations.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:yolo_live_detection/camera_page.dart';
import 'package:yolo_live_detection/main.dart';
import 'package:yolo_live_detection/object_labels.dart';

void main() {
  testWidgets(
    'application selects Russian Material and TalkBack localization',
    (tester) async {
      late MaterialApp app;
      await tester.pumpWidget(
        Builder(
          builder: (context) {
            app = const MyApp().build(context) as MaterialApp;
            return const SizedBox();
          },
        ),
      );
      expect(app.locale, const Locale('ru'));
      expect(app.supportedLocales, [const Locale('ru')]);
      expect(app.localizationsDelegates, GlobalMaterialLocalizations.delegates);
    },
  );

  testWidgets('photo controls have one Russian button label per action', (
    tester,
  ) async {
    final semantics = tester.ensureSemantics();
    await tester.pumpWidget(
      const MaterialApp(
        locale: Locale('ru'),
        supportedLocales: [Locale('ru')],
        localizationsDelegates: GlobalMaterialLocalizations.delegates,
        home: CameraPage(),
      ),
    );
    await tester.pumpAndSettle();
    for (final label in ['Камера', 'Галерея', 'Найти объекты']) {
      final node = tester.getSemantics(find.text(label));
      expect(node.label, label);
      expect(find.bySemanticsLabel(label), findsOneWidget);
    }
    expect(find.text('Camera'), findsNothing);
    expect(find.text('No image selected'), findsNothing);
    semantics.dispose();
  });

  test('model identifiers get Russian display labels without API changes', () {
    expect(russianObjectLabel('Stairs'), 'Лестница');
    expect(russianObjectLabel('Teraffic Barrel'), 'Дорожное ограждение');
    expect(russianObjectLabel('unknown-new-class'), 'Объект');
  });
}
