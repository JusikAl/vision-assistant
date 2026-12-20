import 'package:flutter_test/flutter_test.dart';
import 'package:navisense/services/yolo_acceleration.dart';
import 'package:navisense/services/yolo_sweep_service.dart';

void main() {
  test('settings are read from their names', () {
    final service = YoloSweepService('t4, t3-big,t4-big-n10,gpu-fp16');
    expect(
      [
        for (final s in service.settings)
          (s.name, s.threads, s.big, s.nice, s.gpu),
      ],
      [
        ('t4', 4, false, -4, ''),
        ('t3-big', 3, true, -4, ''),
        ('t4-big-n10', 4, true, -10, ''),
        ('gpu-fp16', 4, false, -4, 'fp16'),
      ],
    );
  });

  test('a misspelt setting stops the run instead of measuring another', () {
    for (final name in ['t9', 'big', 't4-fast', 'gpu', '']) {
      expect(() => YoloSweepService(name), throwsArgumentError);
    }
  });

  test('ordinary builds do not cycle settings', () {
    expect(YoloBuildFlags.sweep, isEmpty);
  });
}
