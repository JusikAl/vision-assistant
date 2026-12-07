import 'dart:io';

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

  // The pixels are platform-specific: the golden was recorded on Windows,
  // and the test font has no Cyrillic, so the labels' missing-glyph boxes
  // (and anti-aliasing) come out differently on Linux CI. The layout tests
  // below check the same picture on every platform. To re-record on
  // Windows: flutter test --update-goldens test/live_detection_painter_test.dart
  testWidgets('boxes and Russian labels match the golden', (tester) async {
    await tester.pumpWidget(frame(detections));
    await expectLater(
      find.byType(RepaintBoundary).first,
      matchesGoldenFile('goldens/live_detection_painter.png'),
    );
  }, skip: !Platform.isWindows);

  group('layout on any platform', () {
    // A 640x480 frame in a 320x400 canvas: scale 0.5, letterboxed 80 px down.
    const canvasSize = Size(320, 400);
    late List<Invocation> calls;

    setUp(() {
      final canvas = TestRecordingCanvas();
      LiveDetectionPainter(
        detections: detections,
        imageWidth: 640,
        imageHeight: 480,
      ).paint(canvas, canvasSize);
      calls = [for (final call in canvas.invocations) call.invocation];
    });

    List<List<dynamic>> argsOf(Symbol method) => [
      for (final call in calls)
        if (call.memberName == method) call.positionalArguments,
    ];

    List<Rect> boxes() => [for (final a in argsOf(#drawRect)) a[0] as Rect];
    List<Rect> labels() => [
      for (final a in argsOf(#drawRRect)) (a[0] as RRect).outerRect,
    ];

    test('boxes are scaled and letterboxed into the canvas', () {
      expect(boxes(), [
        const Rect.fromLTRB(20, 110, 100, 310), // Person
        const Rect.fromLTRB(150, 180, 310, 290), // Car
        const Rect.fromLTRB(0, 80, 60, 100), // Stairs
      ]);
    });

    test('each label sits on its box and stays inside the canvas', () {
      final box = boxes(), label = labels();
      expect(label, hasLength(3));
      for (var i = 0; i < 3; i++) {
        final l = label[i];
        expect(l.bottom, moreOrLessEquals(box[i].top), reason: 'label $i');
        expect(
          l.left,
          moreOrLessEquals(
            box[i].left.clamp(0.0, canvasSize.width - l.width).toDouble(),
          ),
          reason: 'label $i',
        );
        expect(l.top, greaterThanOrEqualTo(0), reason: 'label $i');
        expect(
          l.right,
          lessThanOrEqualTo(canvasSize.width + 1e-9),
          reason: 'label $i',
        );
      }
      // The long car label is pulled left so it is not cut off.
      expect(label[1].left, lessThan(box[1].left));
    });

    test('text is drawn inside its label', () {
      final label = labels();
      final offsets = [for (final a in argsOf(#drawParagraph)) a[1] as Offset];
      expect(offsets, [for (final l in label) l.topLeft + const Offset(6, 4)]);
    });

    test('labels are Russian; distance only within 0.5-5 m', () {
      expect(detections.map(LiveDetectionPainter.labelFor).toList(), [
        'Человек 91%',
        'Автомобиль 66% · оценка ≈3,4 м',
        'Лестница 50%',
      ]);
    });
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
