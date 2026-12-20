import 'package:flutter_test/flutter_test.dart';
import 'package:navisense/services/yolo_engine_race.dart';

void main() {
  late Duration now;
  late EngineRace race;
  setUp(() {
    now = Duration.zero;
    race = EngineRace(clock: () => now, warmUpFrames: EngineRace.settleFrames);
  });

  /// Feeds [frames] frames; each takes what its engine needs now.
  List<YoloEngine> run(int frames, {required double cpu, required double gpu}) {
    final used = <YoloEngine>[];
    for (var i = 0; i < frames; i++) {
      final engine = race.next;
      used.add(engine);
      final ms = engine == YoloEngine.cpu ? cpu : gpu;
      now += Duration(microseconds: (ms * 1000).round());
      race.add(engine, ms);
    }
    return used;
  }

  const round = EngineRace.sampleFrames + EngineRace.settleFrames;

  test('stays on the CPU until the GPU is ready', () {
    expect(run(200, cpu: 170, gpu: 80), everyElement(YoloEngine.cpu));
    expect(race.cpuMs, 170);
    expect(race.gpuMs, isNull);
  });

  test('a faster GPU wins after one round and stays', () {
    race.gpuReady();
    final used = run(1000, cpu: 170, gpu: 80);
    expect(used.indexOf(YoloEngine.gpu), round);
    expect(used.skip(round), everyElement(YoloEngine.gpu));
    expect(race.active, YoloEngine.gpu);
    expect((race.cpuMs, race.gpuMs), (170, 80));
  });

  test('the CPU is not judged by the first seconds of detection', () {
    race = EngineRace(clock: () => now)..gpuReady();
    // Measured on a CPH2727: the CPU frames while everything starts, then
    // the usual ones; the GPU needs 161.
    expect(run(40, cpu: 250, gpu: 161), everyElement(YoloEngine.cpu));
    run(200, cpu: 131, gpu: 161);
    expect(race.active, YoloEngine.cpu);
    expect((race.cpuMs, race.gpuMs), (131, 161));
  });

  test('an equal GPU does not replace the CPU', () {
    race.gpuReady();
    run(200, cpu: 177, gpu: 173);
    expect(race.active, YoloEngine.cpu);
  });

  test('a slower GPU gets one round and is not tried again', () {
    race.gpuReady();
    final used = run(2000, cpu: 100, gpu: 140);
    expect(used.where((e) => e == YoloEngine.gpu), hasLength(round));
    expect(race.active, YoloEngine.cpu);
  });

  test('changes its mind when the active engine slows down', () {
    race.gpuReady();
    run(100, cpu: 170, gpu: 80);
    expect(race.active, YoloEngine.gpu);
    // The GPU gets hot and now needs more than the CPU did.
    now += EngineRace.rematchAfter;
    run(round + round, cpu: 170, gpu: 300);
    expect(race.active, YoloEngine.cpu);
    // Both got slow: the comparison is fresh, so there is no endless retry.
    now += EngineRace.rematchAfter;
    final used = run(600, cpu: 280, gpu: 300);
    expect(used, everyElement(YoloEngine.cpu));
  });

  test('a rematch waits a minute and needs a clear reason', () {
    race.gpuReady();
    run(2 * round, cpu: 170, gpu: 80);
    expect(race.active, YoloEngine.gpu);
    expect(run(60, cpu: 170, gpu: 200), everyElement(YoloEngine.gpu));
    run(EngineRace.sampleFrames, cpu: 170, gpu: 180);
    now += EngineRace.rematchAfter;
    expect(
      run(200, cpu: 170, gpu: 180),
      everyElement(YoloEngine.gpu),
      reason: '6 % slower is noise',
    );
  });

  test('one slow frame does not decide', () {
    race.gpuReady();
    run(round, cpu: 170, gpu: 80);
    for (var i = 0; i < round; i++) {
      race.add(race.next, i % 5 == 0 ? 900 : 80);
    }
    expect(race.active, YoloEngine.gpu);
    expect(race.gpuMs, 80);
  });

  test('the winner of an earlier run starts at once', () {
    race.gpuReady(cpuMs: 170, gpuMs: 80);
    expect(race.next, YoloEngine.gpu);
    final other = EngineRace(clock: () => now)
      ..gpuReady(cpuMs: 100, gpuMs: 140);
    expect(other.next, YoloEngine.cpu);
  });

  test('without the GPU everything goes to the CPU', () {
    race.gpuReady(cpuMs: 170, gpuMs: 80);
    race.gpuGone();
    expect(run(200, cpu: 170, gpu: 80), everyElement(YoloEngine.cpu));
    expect(race.gpuMs, isNull);
  });

  test('a frame of the engine that was just replaced is not counted', () {
    race.gpuReady(cpuMs: 170, gpuMs: 80);
    expect(race.add(YoloEngine.cpu, 5), isFalse);
    expect(race.cpuMs, 170);
  });
}
