import 'package:flutter/foundation.dart';

/// Opt-in release diagnostics; errors and critical warnings use their own logs.
const appDiagnosticsEnabled =
    !kReleaseMode || bool.fromEnvironment('APP_DIAGNOSTICS_ENABLED');

void diagnosticLog(String message) {
  if (appDiagnosticsEnabled) debugPrint(message);
}

/// Transcripts require a separate explicit opt-in, including debug builds.
void voiceDiagnosticLog(String message) {
  if (const bool.fromEnvironment('VOICE_DIAGNOSTICS_ENABLED')) {
    debugPrint(message);
  }
}
