import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:yolo_live_detection/widgets/live_detection_painter.dart';

Widget frame(List<dynamic> detections, {int width = 640, int height = 480}) =>
    Center(
      child: RepaintBoundary(
        child: SizedBox(
          width: 320,
          height: 400, // taller than 4:3 -> letterboxed vertically
          child: ColoredBox(
            color: Colors.black,
            child: CustomPaint(
              painter: LiveDetectionPainter(
                detections: detections,
                imageWidth: width,
                imageHeight: height,
              ),
            ),
          ),
        ),
      ),
    );

void main() {
  final detections = <dynamic>[
    {
      'class_name': 'Person',
      'confidence': 0.91,
      'bbox': [40, 60, 200, 460],
    },
    {
      'class_name': 'Car',
      'confidence': 0.66,
      'bbox': [300, 200, 620, 420],
      'distance_m': 3.4, // shown as an estimate
    },
    {
      'class_name': 'Stairs',
      'confidence': 0.5,
      'bbox': [0, 0, 120, 40], // label must stay inside the canvas
      'distance_m': 12.0, // outside the trusted range -> not shown
    },
  ];

  testWidgets('boxes and Russian labels match the golden', (tester) async {
    await tester.pumpWidget(frame(detections));
    await expectLater(
      find.byType(RepaintBoundary).first,
      matchesGoldenFile('goldens/live_detection_painter.png'),
    );
  });

  testWidgets('malformed detections are skipped without throwing', (
    tester,
  ) async {
    await tester.pumpWidget(
      frame([
        'not a map',
        {'bbox': 'oops'},
        {
          'bbox': [1, 2],
        },
        {
          'bbox': [1, 2, 'x', 4],
        },
        {
          'class_name': null,
          'confidence': null,
          'bbox': [10, 10, 50, 50],
        },
      ]),
    );
    expect(tester.takeException(), isNull);
  });

  testWidgets('zero-size image paints nothing', (tester) async {
    await tester.pumpWidget(frame(detections, width: 0, height: 0));
    expect(tester.takeException(), isNull);
  });

  test('repaints only when inputs change', () {
    final a = LiveDetectionPainter(
      detections: detections,
      imageWidth: 640,
      imageHeight: 480,
    );
    expect(
      a.shouldRepaint(
        LiveDetectionPainter(
          detections: detections,
          imageWidth: 640,
          imageHeight: 480,
        ),
      ),
      isFalse,
    );
    expect(
      a.shouldRepaint(
        LiveDetectionPainter(
          detections: const [],
          imageWidth: 640,
          imageHeight: 480,
        ),
      ),
      isTrue,
    );
    expect(
      a.shouldRepaint(
        LiveDetectionPainter(
          detections: detections,
          imageWidth: 480,
          imageHeight: 640,
        ),
      ),
      isTrue,
    );
  });
}
