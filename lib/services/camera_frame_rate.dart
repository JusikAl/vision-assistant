import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';

/// Frame rate the app asks the camera for. The detector uses 4-5 frames per
/// second, the camera's own 24-30 only heat the phone: its service took about
/// one core (CPH2727, 2026-12-20).
///
/// `--dart-define=CAMERA_FPS=0` leaves the rate to the camera.
const cameraTargetFps = int.fromEnvironment('CAMERA_FPS', defaultValue: 15);

/// [target] when the camera lists exactly that fixed range, else null: the
/// camera then keeps its own rate. [ranges] are Android's
/// CONTROL_AE_AVAILABLE_TARGET_FPS_RANGES as [lower, upper] pairs; a range
/// outside this list is not guaranteed to work.
int? supportedFixedFps(List<Object?>? ranges, int target) {
  if (ranges == null || target <= 0) return null;
  for (final range in ranges) {
    if (range is List &&
        range.length == 2 &&
        range[0] == target &&
        range[1] == target) {
      return target;
    }
  }
  return null;
}

/// Asks Android which rates the camera [cameraId] supports. Never throws:
/// without an answer the camera works as before.
Future<int?> readSupportedCameraFps(
  String cameraId, {
  int target = cameraTargetFps,
  MethodChannel channel = const MethodChannel('navisense/device'),
}) async {
  if (kIsWeb || defaultTargetPlatform != TargetPlatform.android) return null;
  try {
    return supportedFixedFps(
      await channel.invokeListMethod<Object?>('cameraFpsRanges', {
        'camera': cameraId,
      }),
      target,
    );
  } catch (error) {
    debugPrint('Camera frame rates unavailable: $error');
    return null;
  }
}
