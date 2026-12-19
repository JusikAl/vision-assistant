import 'dart:async';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:navisense/services/ocr_text.dart';
import 'package:navisense/services/text_reader.dart';
import 'package:navisense/services/vlm_service.dart';

class FakeRecognizer implements TextRecognizer {
  final calls = <(int, double?)>[];
  List<OcrLine> lines = const [OcrLine('АПТЕКА 24', height: 30, width: 200)];
  Completer<List<OcrLine>>? gate;
  Object? error;

  @override
  Future<void> warmUp() async => throw PlatformException(code: 'ocr');

  @override
  Future<List<OcrLine>> read(Uint8List jpeg, double? roll) async {
    calls.add((jpeg.first, roll));
    final waiting = gate;
    if (waiting != null) return waiting.future;
    if (error != null) throw error!;
    return lines;
  }
}

void main() {
  late FakeRecognizer ocr;
  late List<String> spoken;
  late List<Object> cancelled;
  late List<String> trace;
  var shots = 0;
  Future<VlmFrame> Function()? capture;

  TextReader reader({
    Future<double?> Function()? roll,
    Duration captureTimeout = const Duration(seconds: 1),
    Duration readTimeout = const Duration(seconds: 1),
  }) => TextReader(
    recognizer: ocr,
    capture: () async =>
        capture?.call() ??
        VlmFrame(Uint8List.fromList([++shots]), DateTime.now()),
    roll: roll,
    speak: (text, owner, isCurrent) async {
      if (isCurrent()) spoken.add(text);
    },
    cancelSpeech: cancelled.add,
    captureTimeout: captureTimeout,
    readTimeout: readTimeout,
  )..onTrace = (moment, {error}) => trace.add(moment);

  setUp(() {
    ocr = FakeRecognizer();
    spoken = [];
    cancelled = [];
    trace = [];
    shots = 0;
    capture = null;
  });

  test('reads one picture with the phone tilt and quotes the sign', () async {
    final service = reader(roll: () async => -90);
    expect(await service.read(VlmTask.read), 'Прочитано: «АПТЕКА 24».');
    expect(ocr.calls, [(1, -90.0)]);
    expect(spoken, ['Прочитано: «АПТЕКА 24».']);
    expect(service.state, ReadingState.idle);
    expect(service.lastMeasurement!['provider'], 'offline_ocr');
    expect(trace, ['request', 'sentence']);
  });

  test('a bus question answers with the number only', () async {
    ocr.lines = const [
      OcrLine('Вокзал', height: 20),
      OcrLine('32', height: 60),
    ];
    final service = reader();
    final answer = service.read(VlmTask.bus);
    expect(service.task, VlmTask.bus);
    expect(await answer, 'Похоже, автобус номер 32, проверьте.');
    expect(ocr.calls.single.$2, isNull);
    expect(() => service.read(VlmTask.describe), throwsArgumentError);
  });

  test('a new request replaces the running one', () async {
    final service = reader();
    final old = ocr.gate = Completer();
    final first = service.read(VlmTask.read);
    await pumpEventQueue();
    expect(service.state, ReadingState.reading);
    ocr.gate = null;
    expect(await service.read(VlmTask.read), 'Прочитано: «АПТЕКА 24».');
    expect(await first, isNull);
    old.complete(const [OcrLine('СТАРЫЙ ТЕКСТ')]);
    await pumpEventQueue();
    expect(spoken, ['Прочитано: «АПТЕКА 24».']);
    expect(ocr.calls.map((c) => c.$1), [1, 2]);
  });

  test('cancelling is silent and ends at once', () async {
    final service = reader();
    ocr.gate = Completer();
    final answer = service.read(VlmTask.read);
    await pumpEventQueue();
    service.cancel();
    expect(await answer, isNull);
    expect(service.state, ReadingState.cancelled);
    expect(spoken, isEmpty);
    expect(cancelled, hasLength(1));
    // A failure after the cancel is nobody's error.
    ocr.gate!.completeError(StateError('late'));
    await pumpEventQueue();
    service.dispose();
    expect(await service.read(VlmTask.read), isNull);
  });

  test('every failure is said, and the next request works', () async {
    final service = reader(
      captureTimeout: const Duration(milliseconds: 20),
      readTimeout: const Duration(milliseconds: 20),
    );
    capture = () => Completer<VlmFrame>().future;
    expect(await service.read(VlmTask.read), isNull);
    capture = () async => throw StateError('no camera');
    expect(await service.read(VlmTask.read), isNull);
    capture = null;
    ocr.error = PlatformException(code: 'ocr', message: 'model');
    expect(await service.read(VlmTask.read), isNull);
    ocr.gate = Completer();
    expect(await service.read(VlmTask.read), isNull);
    expect(spoken, [
      TextReader.noPicture,
      TextReader.noPicture,
      TextReader.failed,
      TextReader.failed,
    ]);
    expect(service.state, ReadingState.error);
    ocr
      ..gate = null
      ..error = null;
    expect(await service.read(VlmTask.read), isNotNull);
  });

  test('a failed warm-up is left to the first request', () async {
    await reader().warmUp();
  });

  test('the native call carries the picture and the tilt', () async {
    final binding = TestWidgetsFlutterBinding.ensureInitialized();
    final calls = <MethodCall>[];
    binding.defaultBinaryMessenger.setMockMethodCallHandler(
      NativeTextRecognizer.channel,
      (call) async {
        calls.add(call);
        return call.method == 'read'
            ? {
                'ms': 5,
                'lines': [
                  {'text': 'ВЫХОД', 'score': .9, 'cx': 10.5, 'angle': -3.0},
                  {'text': ' '},
                ],
              }
            : null;
      },
    );
    const native = NativeTextRecognizer();
    await native.warmUp();
    final lines = await native.read(Uint8List.fromList([7]), 12.5);
    expect((lines.single.text, lines.single.cx), ('ВЫХОД', 10.5));
    expect(calls.map((c) => c.method), ['warmUp', 'read']);
    expect(calls.last.arguments, {
      'jpeg': Uint8List.fromList([7]),
      'roll': 12.5,
    });
  });
}
