import 'package:flutter_test/flutter_test.dart';
import 'package:navisense/services/screen_awake.dart';

void main() {
  test('only changes reach the platform', () {
    final sent = <bool>[];
    final screen = ScreenAwake(apply: (on) async => sent.add(on));
    screen
      ..set(false)
      ..set(true)
      ..set(true)
      ..set(false)
      ..set(false);
    expect(sent, [true, false]);
    expect(screen.isOn, isFalse);
  });
}
