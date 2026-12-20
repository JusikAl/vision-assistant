import 'package:flutter/material.dart';
import 'package:flutter_localizations/flutter_localizations.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:navisense/pages/beta_welcome.dart';
import 'package:navisense/pages/beta_diagnostics_page.dart';
import 'package:navisense/services/beta_diagnostics.dart';

class FakeBetaPlatform extends BetaPlatform {
  FakeBetaPlatform({this.accepted = false});
  bool accepted;
  int accepts = 0, shares = 0;
  String? report;
  @override
  Future<Map<String, dynamic>> metadata() async => {
    'welcome_accepted': accepted,
  };
  @override
  Future<void> acceptWelcome() async {
    accepts++;
    accepted = true;
  }

  @override
  Future<void> share(String json) async {
    shares++;
    report = json;
  }
}

Widget localized(Widget child) => MaterialApp(
  locale: const Locale('ru'),
  supportedLocales: const [Locale('ru')],
  localizationsDelegates: GlobalMaterialLocalizations.delegates,
  home: child,
);

void main() {
  testWidgets(
    'first launch mounts navigation only after explicit acknowledgement',
    (tester) async {
      final platform = FakeBetaPlatform();
      var builds = 0;
      await tester.pumpWidget(
        localized(
          BetaWelcomeGate(
            platform: platform,
            child: Builder(
              builder: (_) {
                builds++;
                return const Text('Navigation mounted');
              },
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();
      expect(builds, 0);
      expect(find.textContaining('экспериментальный прототип'), findsOneWidget);
      // Before consent the user learns where frames and coordinates go.
      expect(find.textContaining('в Anthropic'), findsOneWidget);
      expect(find.textContaining('в 2ГИС'), findsOneWidget);
      final button = find.text('Начать тестирование');
      await tester.ensureVisible(button);
      await tester.tap(button);
      await tester.pumpAndSettle();
      expect(builds, 1);
      expect(platform.accepts, 1);
    },
  );
  testWidgets('accepted beta welcome survives an update without a new prompt', (
    tester,
  ) async {
    final platform = FakeBetaPlatform(accepted: true);
    await tester.pumpWidget(
      localized(
        BetaWelcomeGate(platform: platform, child: const Text('Ready')),
      ),
    );
    await tester.pumpAndSettle();
    expect(find.text('Ready'), findsOneWidget);
    expect(find.text('Начать тестирование'), findsNothing);
  });
  testWidgets(
    'diagnostics shares only on button action and avoids reading wake phrase',
    (tester) async {
      final semantics = tester.ensureSemantics();
      final platform = FakeBetaPlatform();
      final model = BetaDiagnostics()..status('oww', 'listening');
      await tester.pumpWidget(
        localized(BetaDiagnosticsPage(diagnostics: model, platform: platform)),
      );
      await tester.pumpAndSettle();
      expect(platform.shares, 0);
      expect(
        find.text('Последний сбой приложения: нет данных'),
        findsOneWidget,
      );
      await tester.ensureVisible(find.text('Поделиться диагностикой'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Поделиться диагностикой'));
      await tester.pumpAndSettle();
      expect(platform.shares, 1);
      expect(platform.report, contains('"transcripts": false'));
      await tester.scrollUntilVisible(
        find.byType(DropdownButtonFormField<int>),
        250,
      );
      await tester.pumpAndSettle();
      expect(find.bySemanticsLabel(RegExp('Ключевая фраза')), findsOneWidget);
      expect(find.bySemanticsLabel(RegExp('Эй, Нави')), findsNothing);
      semantics.dispose();
      await tester.pumpWidget(const SizedBox());
      model.dispose();
    },
  );
}
