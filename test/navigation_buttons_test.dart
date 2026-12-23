// The navigation buttons: the sheet with places, and the same search and
// guidance as by voice in the real controller. 2GIS and the GPS are replaced.
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart' show PlatformException;
import 'package:flutter_test/flutter_test.dart';
import 'package:navisense/pages/live_camera_page.dart';
import 'package:navisense/services/live_detection_controller.dart';
import 'package:navisense/services/navigation/dgis_client.dart';
import 'package:navisense/services/navigation/place_category.dart';
import 'package:navisense/widgets/navigation_sheet.dart';

import 'navigation_test.dart' show FakeLocation, FakeMaps, north;
import 'test_mode_controller_test.dart' show FakeNative, until;

void main() {
  final binding = TestWidgetsFlutterBinding.ensureInitialized();

  group('sheet', () {
    Future<List<NavigationChoice?>> open(
      WidgetTester tester, {
      String? lastPlace,
      double textScale = 1,
    }) async {
      tester.view.physicalSize = const Size(360, 640);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);
      final picked = <NavigationChoice?>[];
      await tester.pumpWidget(
        MaterialApp(
          builder: (context, child) => MediaQuery(
            data: MediaQuery.of(context)
                .copyWith(textScaler: TextScaler.linear(textScale)),
            child: child!,
          ),
          home: Builder(
            builder: (context) => TextButton(
              onPressed: () async => picked.add(
                await NavigationSheet.show(context, lastPlace: lastPlace),
              ),
              child: const Text('open'),
            ),
          ),
        ),
      );
      await tester.tap(find.text('open'));
      await tester.pumpAndSettle();
      return picked;
    }

    testWidgets('a place button returns its category', (tester) async {
      final picked = await open(tester);
      expect(find.textContaining('Вести:'), findsNothing);
      await tester.tap(find.text('Аптека'));
      await tester.pumpAndSettle();
      expect(picked.single?.place, PlaceCategory.pharmacy);
    });

    testWidgets('the last place is offered again', (tester) async {
      final picked = await open(tester, lastPlace: 'Европа');
      await tester.tap(find.text('Вести: Европа'));
      await tester.pumpAndSettle();
      expect(picked.single, isNotNull);
      expect(picked.single!.place, isNull);
    });

    testWidgets('a typed place; an empty one is not searched', (tester) async {
      final picked = await open(tester);
      await tester.tap(find.byTooltip('Найти'));
      await tester.pumpAndSettle();
      expect(picked, isEmpty);
      await tester.enterText(find.byType(TextField), ' кафе ');
      await tester.tap(find.byTooltip('Найти'));
      await tester.pumpAndSettle();
      expect(picked.single?.place, const SpokenPlace('кафе'));
    });

    testWidgets('closing it picks nothing', (tester) async {
      final picked = await open(tester);
      await tester.tapAt(const Offset(180, 5));
      await tester.pumpAndSettle();
      expect(picked, [null]);
    });

    testWidgets('fits a small screen with doubled text', (tester) async {
      await open(tester, lastPlace: 'Европа', textScale: 2);
      expect(tester.takeException(), isNull);
    });
  });

  testWidgets('the camera screen opens the sheet', (tester) async {
    tester.view.physicalSize = const Size(360, 740);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    final base = Directory.systemTemp.createTempSync('navigation_page');
    addTearDown(() => base.deleteSync(recursive: true));
    FakeNative(binding.defaultBinaryMessenger, base);
    // The fake event channels report an error of their own in widget tests.
    final layoutErrors = <String>[], report = FlutterError.onError;
    FlutterError.onError = (details) {
      if (details.exception is! PlatformException) {
        layoutErrors.add(details.exceptionAsString());
      }
    };
    await tester.pumpWidget(const MaterialApp(home: LiveCameraPage()));
    await tester.pump(const Duration(milliseconds: 100));
    FlutterError.onError = report;
    expect(layoutErrors, isEmpty);

    await tester.tap(find.text('Куда идти'));
    await tester.pump();
    await tester.pump(const Duration(seconds: 1));
    expect(find.text('Аптека'), findsOneWidget);
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox());
    await tester.pump(const Duration(seconds: 30));
  });

  group('controller', () {
    late Directory base;
    late FakeLocation location;
    late FakeMaps maps;
    late LiveDetectionController live;

    setUp(() async {
      base = Directory.systemTemp.createTempSync('navigation');
      FakeNative(binding.defaultBinaryMessenger, base);
      location = FakeLocation();
      maps = FakeMaps()
        ..places = [
          Place(
            name: 'Европа',
            address: 'Абая, 1',
            location: north(200),
            distance: 200,
          ),
        ];
      live = LiveDetectionController(
        places: maps,
        router: maps,
        location: location,
      )..start();
      await until(() => live.wakeListening, 'the wake word listens');
    });

    tearDown(() async {
      live.dispose();
      await Future<void>.delayed(const Duration(milliseconds: 100));
      if (base.existsSync()) base.deleteSync(recursive: true);
    });

    test('find, cancel and start again', () async {
      expect(live.navigationTarget, isNull);
      await live.startRoute();
      expect(live.navigationText, contains('Сначала найдите место'));

      await live.findPlace(PlaceCategory.pharmacy);
      expect(maps.lastQuery, PlaceCategory.pharmacy);
      expect(live.guiding, isTrue);
      expect(live.navigationBusy, isFalse);
      expect(live.navigationText, contains('Ближайшая аптека «Европа»'));
      expect(live.navigationText, contains('Маршрут до цели'));

      await live.stopRoute();
      expect(live.guiding, isFalse);
      expect(live.navigationText, 'Маршрут отменён.');

      expect(live.navigationTarget, 'Европа');
      await live.startRoute();
      expect(live.guiding, isTrue);
      expect(maps.routes, 2);
    });

    test('a second press while searching does nothing', () async {
      final first = live.findPlace(PlaceCategory.pharmacy);
      expect(live.navigationBusy, isTrue);
      await live.findPlace(PlaceCategory.store);
      await first;
      expect(maps.lastQuery, PlaceCategory.pharmacy);
      expect(maps.routes, 1);
    });

    test('an error is shown and the button works again', () async {
      location.error = const NavigationException('Геолокация выключена.');
      await live.findPlace(PlaceCategory.pharmacy);
      expect(live.navigationText, 'Геолокация выключена.');
      expect(live.navigationBusy, isFalse);
      expect(live.guiding, isFalse);
    });
  });
}
