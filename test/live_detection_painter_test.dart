import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:navisense/core/detection.dart';
import 'package:navisense/widgets/live_detection_painter.dart';

Widget frame(List<Detection> detections, {int width = 640, int height = 480}) =>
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
  final detections = Detection.parseAll([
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
  ]);

  testWidgets('boxes and Russian labels match the golden', (tester) async {
    await tester.pumpWidget(frame(detections));
    await expectLater(
      find.byType(RepaintBoundary).first,
      matchesGoldenFile('goldens/live_detection_painter.png'),
    );
  });

  test('malformed detections are dropped before painting', () {
    expect(detections, hasLength(3));
    expect(
      Detection.parseAll([
        'not a map',
        {'bbox': 'oops'},
        {
          'class_name': 'Car',
          'confidence': 0.5,
          'bbox': [1, 2],
        },
        {
          'class_name': 'Car',
          'confidence': 0.5,
          'bbox': [1, 2, 'x', 4],
        },
        {
          'class_name': null,
          'confidence': null,
          'bbox': [10, 10, 50, 50],
        },
        {
          'class_name': 'Car',
          'confidence': 1.5,
          'bbox': [10, 10, 50, 50],
        },
        {
          'class_name': 'Car',
          'confidence': 0.5,
          'bbox': [50, 10, 10, 50], // x2 < x1
        },
      ]),
      isEmpty,
    );
    expect(detections[1].distanceM, 3.4);
    expect(detections.first.toJson()['bbox'], [40.0, 60.0, 200.0, 460.0]);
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
