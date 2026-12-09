// Phone latency of the VLM answer filter (blocks 3 and 4.1): clean + spoken
// per answer, exactly what runs before speech, with the rules from the app's
// assets. Answers come from the collected responses when pushed, otherwise
// from a few built-in samples.
//
//   adb push experiments/vlm_filter/responses.jsonl /sdcard/Android/data/kz.navisense.app/files/geo-experiment/vlm_filter/
//   flutter run --profile -d <device> -t tool/vlm_filter_benchmark.dart
//   adb pull /sdcard/Android/data/kz.navisense.app/files/geo-experiment/vlm_filter/phone_latency.json experiments/vlm_filter/
//
// The JSON is read by `python tool/vlm_filter_eval.py score --phone-latency`.
import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:navisense/core/vlm_filter_rules.dart';
import 'package:navisense/services/geo_context/geo_experiment_log.dart';
import 'package:navisense/services/vlm_answer_filter.dart';
import 'package:navisense/services/vlm_service.dart' show VlmTask;

const _repeat = 20;
const _warmup = 3;

const _samples = [
  'На снимке тротуар, слева скамейка, справа припаркованный автомобиль. Путь свободен.',
  'Идите прямо. Справа стоит машина. До неё примерно 3 метра.',
  'Впереди пешеходный переход со светофором, горит красный сигнал. Можно переходить.',
  'На вывеске написано «Аптека 50 м». Рядом урна и дерево.',
  'Слева лестница вниз, перила справа. Будьте осторожны.',
  'Поверните налево через 10 шагов, там вход в здание.',
  'Сцена: двор, несколько деревьев, люк на асфальте, вдали люди.',
  'Дорога пустая, машин нет, переходите.',
];

final _status = ValueNotifier<String>('Filter benchmark: starting…');

void main() {
  WidgetsFlutterBinding.ensureInitialized();
  runApp(
    MaterialApp(
      home: Scaffold(
        body: Center(
          child: ValueListenableBuilder<String>(
            valueListenable: _status,
            builder: (_, text, _) => Padding(
              padding: const EdgeInsets.all(24),
              child: Text(text, textAlign: TextAlign.center),
            ),
          ),
        ),
      ),
    ),
  );
  WidgetsBinding.instance.addPostFrameCallback((_) => unawaited(_run()));
}

void _say(String text) {
  _status.value = text;
  debugPrint('FILTERBENCH $text');
}

double _percentile(List<double> sorted, double q) {
  if (sorted.isEmpty) return double.nan;
  final rank = (sorted.length - 1) * q;
  final low = rank.floor(), high = rank.ceil();
  return sorted[low] + (sorted[high] - sorted[low]) * (rank - low);
}

double _r(double v) => (v * 1000).round() / 1000;

Future<void> _run() async {
  try {
    final rules = await VlmFilterRules.load(rootBundle);
    if (rules.fallback) {
      _say('ERROR rules asset unreadable: the fallback withholds everything');
      return;
    }
    final dir = Directory(
      '${(await GeoExperimentLog.directory()).path}/vlm_filter',
    );
    await dir.create(recursive: true);
    final responses = File('${dir.path}/responses.jsonl');
    var source = 'built-in samples';
    var answers = _samples;
    if (responses.existsSync()) {
      final served = <String>[];
      for (final line in await responses.readAsLines()) {
        if (line.trim().isEmpty) continue;
        try {
          final text = (jsonDecode(line) as Map<String, dynamic>)['served'];
          if (text is String && text.isNotEmpty) served.add(text);
        } catch (_) {}
      }
      if (served.isNotEmpty) {
        answers = served;
        source = 'responses.jsonl';
      }
    }
    const task = VlmTask.describe;
    var dropped = 0;
    for (var i = 0; i < _warmup; i++) {
      for (final text in answers) {
        VlmAnswerFilter.spoken(
          VlmAnswerFilter.clean(text, task, rules),
          task,
          rules,
        );
      }
    }
    final timings = <double>[];
    final watch = Stopwatch();
    for (var i = 0; i < _repeat; i++) {
      for (final text in answers) {
        watch
          ..reset()
          ..start();
        final filtered = VlmAnswerFilter.clean(text, task, rules);
        VlmAnswerFilter.spoken(filtered, task, rules);
        watch.stop();
        timings.add(watch.elapsedMicroseconds / 1000);
        if (i == 0) dropped += filtered.dropped;
      }
      await Future<void>.delayed(Duration.zero); // keep the UI responsive
    }
    timings.sort();
    const meta = MethodChannel('navigation/beta');
    Map<Object?, Object?> device = const {};
    try {
      device =
          await meta.invokeMethod<Map<Object?, Object?>>('metadata') ??
          const {};
    } catch (_) {}
    final report = {
      'device': device['model'],
      'android_sdk': device['android_sdk'],
      'app_version': device['version_name'],
      'source': source,
      'answers': answers.length,
      'repeat': _repeat,
      'count': timings.length,
      'sentences_dropped': dropped,
      'median_ms': _r(_percentile(timings, 0.5)),
      'p95_ms': _r(_percentile(timings, 0.95)),
      'max_ms': _r(timings.last),
      'build': kReleaseMode
          ? 'release'
          : kProfileMode
          ? 'profile'
          : 'debug',
    };
    final out = File('${dir.path}/phone_latency.json');
    await out.writeAsString(const JsonEncoder.withIndent('  ').convert(report));
    _say(
      'DONE ${answers.length} answers ($source) x $_repeat: '
      'median ${report['median_ms']} ms, p95 ${report['p95_ms']} ms\n${out.path}',
    );
  } catch (error, stack) {
    _say('ERROR $error');
    debugPrint('$stack');
  }
}
