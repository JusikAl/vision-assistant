import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:navisense/services/safety_service.dart';
import 'package:navisense/services/yolo_postprocessor.dart';
import 'package:navisense/services/yolo_preprocessor.dart';

void main() {
  final geometry = PreparedYoloInput(
    bytes: Uint8List(0),
    sourceWidth: 320,
    sourceHeight: 320,
    scale: 1,
    padLeft: 0,
    padTop: 0,
  );
  void put(
    Float32List output,
    int index,
    int classId,
    double score, {
    double x = .5,
    double y = .5,
    double w = .2,
    double h = .6,
  }) {
    output[index] = x;
    output[2100 + index] = y;
    output[4200 + index] = w;
    output[6300 + index] = h;
    output[(4 + classId) * 2100 + index] = score;
  }

  test(
    'tracing leaves production output unchanged and records class-aware NMS',
    () {
      final output = Float32List(29 * 2100);
      put(output, 0, 3, .9);
      put(output, 1, 3, .8);
      put(output, 2, 2, .85);
      final decisions = <Map<String, Object?>>[];
      final normal = YoloPostprocessor.decodeFromFloat32(output, [
        1,
        29,
        2100,
      ], geometry);
      final traced = YoloPostprocessor.decodeFromFloat32(
        output,
        [1, 29, 2100],
        geometry,
        onDecision: decisions.add,
      );
      expect(traced, normal);
      expect(traced, hasLength(2));
      expect(
        decisions.singleWhere((d) => d['reason'] == 'NMS')['candidate_index'],
        1,
      );
      expect(
        traced.map((d) => d['class_name']),
        containsAll(['Person', 'Car']),
      );
    },
  );
  test('maximum detections can exclude a low-confidence Person and records the cause', () {
    final output = Float32List(29 * 2100);
    for (var i = 0; i < 40; i++) {
      put(
        output,
        i,
        2,
        .9,
        x: (i % 8 + .5) / 8,
        y: (i ~/ 8 + .5) / 5,
        w: .05,
        h: .05,
      );
    }
    put(output, 40, 3, .4);
    final decisions = <Map<String, Object?>>[];
    final result = YoloPostprocessor.decodeFromFloat32(
      output,
      [1, 29, 2100],
      geometry,
      onDecision: decisions.add,
    );
    expect(result, hasLength(40));
    expect(
      decisions.singleWhere((d) => d['reason'] == 'MAX_DETECTIONS')['class_id'],
      3,
    );
  });
  test('tiny and edge persons have explicit geometry behavior', () {
    final output = Float32List(29 * 2100);
    put(output, 0, 3, .9, x: .001, w: .05);
    put(output, 1, 3, .8, x: .8, w: .001);
    final decisions = <Map<String, Object?>>[];
    final result = YoloPostprocessor.decodeFromFloat32(
      output,
      [1, 29, 2100],
      geometry,
      onDecision: decisions.add,
    );
    expect(result, hasLength(1));
    expect((result.single['bbox'] as List).first, 0);
    expect(decisions.any((d) => d['reason'] == 'SUBPIXEL_BOX'), isTrue);
  });
  test('YOLO floor is strictly greater than .10 and Safety cutoff is a separate stage', () {
    // The decoder keeps every box above 0.10 (decode.confidence in
    // assets/config/safety_thresholds.json); the per-class warning
    // threshold is applied later, in SafetyService.
    final output = Float32List(29 * 2100);
    put(output, 0, 3, .09);
    expect(
      YoloPostprocessor.decodeFromFloat32(output, [1, 29, 2100], geometry),
      isEmpty,
    );
    put(output, 0, 3, .12);
    final kept = YoloPostprocessor.decodeFromFloat32(output, [
      1,
      29,
      2100,
    ], geometry).single;
    expect(kept['class_name'], 'Person');
    expect(SafetyService.minConfidence('Person'), greaterThan(.12));
  });
}
