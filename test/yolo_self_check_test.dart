import 'dart:io';
import 'dart:typed_data';

import 'package:crypto/crypto.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:navisense/services/adaptive_yolo_service.dart';
import 'package:navisense/services/yolo_postprocessor.dart';
import 'package:navisense/services/yolo_self_check.dart';

void main() {
  final stored = File(AdaptiveYoloService.gpuCheckAsset)
      .readAsBytesSync()
      .buffer
      .asInt16List();
  const channels = YoloPostprocessor.channels;
  const anchors = 2457;
  final answers = [
    for (var i = 0; i < stored.length; i += channels * anchors)
      Int16List.sublistView(stored, i, i + channels * anchors),
  ];
  final expected = answers.first;
  Float32List answer() => Float32List.fromList([
    for (final value in expected) value / yoloCheckScale,
  ]);

  test('the known answer belongs to the bundled float model', () {
    // Both files are written together by tool/gpu_check_asset.py.
    expect(
      sha256
          .convert(File(AdaptiveYoloService.gpuModelAsset).readAsBytesSync())
          .toString(),
      '90d677cd765e1fa586ae333ef42ffb31eaa79e4782e344e678201638d57fe7ad',
    );
    expect(answers.length, yoloCheckSeeds.length);
    // Each picture shows the model at least one certain object.
    for (final answer in answers) {
      final best = answer.skip(4 * anchors).reduce((a, b) => a > b ? a : b);
      expect(best / yoloCheckScale, greaterThan(0.45));
    }
  });

  test('the picture never changes, in both layouts', () {
    final planes = yoloCheckInput(
      width: 288,
      height: 416,
      nhwc: false,
      seed: yoloCheckSeeds.first,
    );
    final pixels = yoloCheckInput(
      width: 288,
      height: 416,
      nhwc: true,
      seed: yoloCheckSeeds.first,
    );
    expect(planes.length, 3 * 288 * 416);
    for (final i in [0, 5000, 70000, 288 * 416 - 1]) {
      for (var c = 0; c < 3; c++) {
        expect(pixels[i * 3 + c], planes[c * 288 * 416 + i]);
      }
    }
    expect(
      sha256.convert(planes.buffer.asUint8List()).toString(),
      _pictureSha256,
    );
  });

  test('accepts the right answer and 16-bit rounding', () {
    expect(YoloCheckResult.of(answer(), expected).passed, isTrue);
    final rounded = answer();
    for (var i = 0; i < rounded.length; i++) {
      rounded[i] += i.isEven ? 0.002 : -0.002;
    }
    expect(YoloCheckResult.of(rounded, expected).passed, isTrue);
  });

  test('refuses wrong classes, wrong boxes and broken numbers', () {
    final wrongClass = answer();
    wrongClass[7 * anchors + 100] += 0.1;
    expect(YoloCheckResult.of(wrongClass, expected).passed, isFalse);

    // The box of the object the model is most certain about.
    var best = 4 * anchors;
    for (var i = best; i < expected.length; i++) {
      if (expected[i] > expected[best]) best = i;
    }
    final wrongBox = answer();
    wrongBox[best % anchors] += 0.03;
    expect(YoloCheckResult.of(wrongBox, expected).passed, isFalse);

    for (final value in [double.nan, double.infinity]) {
      final broken = answer()..[12] = value;
      expect(YoloCheckResult.of(broken, expected).passed, isFalse);
    }
    expect(
      YoloCheckResult.of(Float32List(expected.length), expected).passed,
      isFalse,
      reason: 'a driver that returns zeros',
    );
    expect(
      () => YoloCheckResult.of(Float32List(29), expected),
      throwsArgumentError,
    );
  });
}

const _pictureSha256 =
    'b90cd7d894cd25705676e681df0c233c0ae5e0a9680f87ccc604cd82616f2f2f';
