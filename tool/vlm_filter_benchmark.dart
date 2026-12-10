// Phone latency of the VLM answer filter (blocks 3 and 4.1): clean + spoken
// per answer, exactly what runs before speech, with the rules from the app's
// assets. Answers come from the collected responses when pushed, otherwise
// from a few built-in samples.
//
//   adb push results/review_fixes/vlm_filter/responses.jsonl /sdcard/Android/data/kz.navisense.app/files/geo-experiment/vlm_filter/
//   flutter run --profile -d <device> -t tool/vlm_filter_benchmark.dart
//   adb pull /sdcard/Android/data/kz.navisense.app/files/geo-experiment/vlm_filter/phone_latency.json results/review_fixes/vlm_filter/
//
// Besides the whole-answer figure it times the streaming path of the app
// (VlmService: clean() per finished sentence with the frame's detector
// evidence, spoken() for the first one): per sentence and per answer (sum of
// its sentences), median of the repeats, then median and p90 over the set.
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
    var evidence = List<Set<String>?>.filled(_samples.length, null);
    if (responses.existsSync()) {
      final served = <String>[];
      final servedEvidence = <Set<String>?>[];
      for (final line in await responses.readAsLines()) {
        if (line.trim().isEmpty) continue;
        try {
          final record = jsonDecode(line) as Map<String, dynamic>;
          final text = record['served'];
          if (text is String && text.isNotEmpty) {
            served.add(text);
            final e = record['evidence'];
            servedEvidence.add(e is List ? {for (final c in e) '$c'} : null);
          }
        } catch (_) {}
      }
      if (served.isNotEmpty) {
        answers = served;
        evidence = servedEvidence;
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
    // Streaming path: one clean() per sentence, as VlmService does.
    final perSentence = <double>[], perAnswer = <double>[];
    for (var a = 0; a < answers.length; a++) {
      final parts = VlmAnswerFilter.sentences(answers[a]);
      final runs = [for (final _ in parts) <double>[]];
      final totals = <double>[];
      for (var i = 0; i < _repeat; i++) {
        var total = 0.0;
        for (var k = 0; k < parts.length; k++) {
          watch
            ..reset()
            ..start();
          final filtered = VlmAnswerFilter.clean(
            parts[k],
            task,
            rules,
            evidence[a],
          );
          if (k == 0 && filtered.text != null) {
            VlmAnswerFilter.spoken(filtered, task, rules);
          }
          watch.stop();
          final ms = watch.elapsedMicroseconds / 1000;
          runs[k].add(ms);
          total += ms;
        }
        totals.add(total);
      }
      for (final r in runs) {
        perSentence.add(_percentile(r..sort(), 0.5));
      }
      perAnswer.add(_percentile(totals..sort(), 0.5));
      if (a % 10 == 0) await Future<void>.delayed(Duration.zero);
    }
    perSentence.sort();
    perAnswer.sort();
    Map<String, Object?> summary(List<double> v) => {
      'n': v.length,
      'median': _r(_percentile(v, 0.5)),
      'p90': _r(_percentile(v, 0.9)),
      'max': v.isEmpty ? null : _r(v.last),
    };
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
      'streaming_per_sentence_ms': summary(perSentence),
      'streaming_per_answer_ms': summary(perAnswer),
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
