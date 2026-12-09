import 'package:flutter/material.dart';
import 'package:flutter_localizations/flutter_localizations.dart';

import 'package:flutter/services.dart' show rootBundle;

import 'core/safety_config.dart';
import 'core/vlm_filter_rules.dart';
import 'pages/live_camera_page.dart';
import 'pages/beta_welcome.dart';

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();

  await Future.wait([
    SafetyConfig.load(rootBundle),
    VlmFilterRules.load(rootBundle),
  ]);
  runApp(const MyApp());
}

class MyApp extends StatelessWidget {
  const MyApp({super.key});

  @override
  Widget build(BuildContext context) {
    return const MaterialApp(
      locale: Locale('ru'),
      supportedLocales: [Locale('ru')],
      localizationsDelegates: GlobalMaterialLocalizations.delegates,
      debugShowCheckedModeBanner: false,
      home: BetaWelcomeGate(child: LiveCameraPage()),
    );
  }
}
