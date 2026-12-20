import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:navisense/services/camera_frame_rate.dart';

void main() {
  final binding = TestWidgetsFlutterBinding.ensureInitialized();

  test('asks for 15 fps only when the camera lists it as a fixed rate', () {
    expect(cameraTargetFps, 15);
    expect(
      supportedFixedFps([
        [15, 15],
        [15, 30],
        [30, 30],
      ], 15),
      15,
    );
    expect(
      supportedFixedFps([
        [15, 30],
        [7, 15],
        [30, 30],
      ], 15),
      isNull,
    );
    expect(supportedFixedFps([], 15), isNull);
    expect(supportedFixedFps(null, 15), isNull);
    expect(supportedFixedFps(['bad', null, <int>[]], 15), isNull);
    expect(
      supportedFixedFps([
        [0, 0],
      ], 0),
      isNull,
    );
  });

  group('native answer', () {
    const channel = MethodChannel('navisense/device');
    void answer(Future<Object?> Function(MethodCall call)? handler) => binding
        .defaultBinaryMessenger
        .setMockMethodCallHandler(channel, handler);
    tearDown(() => answer(null));

    test('is read for the chosen camera', () async {
      MethodCall? asked;
      answer((call) async {
        asked = call;
        return [
          [15, 15],
          [30, 30],
        ];
      });
      expect(await readSupportedCameraFps('0'), 15);
      expect(asked!.method, 'cameraFpsRanges');
      expect(asked!.arguments, {'camera': '0'});
    });

    test('missing or failing keeps the camera default', () async {
      expect(await readSupportedCameraFps('0'), isNull); // no handler
      answer((_) async => throw PlatformException(code: 'device_failed'));
      expect(await readSupportedCameraFps('0'), isNull);
    });
  });
}
