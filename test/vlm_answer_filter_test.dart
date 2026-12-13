import 'dart:convert';
import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:navisense/core/vlm_filter_rules.dart';
import 'package:navisense/services/vlm_answer_filter.dart';
import 'package:navisense/services/vlm_service.dart';

void main() {
  String? describe(String text) =>
      VlmAnswerFilter.clean(text, VlmTask.describe).text;

  // Shared with backend/tests/test_vlm_answer_filter.py: both filters must
  // give the same answer for every case.
  final cases = jsonDecode(
    File('test/fixtures/vlm_filter_cases.json').readAsStringSync(),
  ) as Map<String, dynamic>;
  final rules = VlmFilterRules.current;
  final category = {for (final r in rules.rules) r.id: r.category};
  VlmTask task(Object? name) => VlmTask.values.byName(name as String);

  test('rules load from the shared file, not the fallback', () {
    expect(rules.fallback, isFalse);
    expect(rules.rules.length, greaterThanOrEqualTo(8));
    expect(
      (cases['sentences'] as List).length + (cases['answers'] as List).length,
      greaterThanOrEqualTo(30),
    );
  });

  group('shared sentence cases', () {
    for (final raw in (cases['sentences'] as List).cast<Map>()) {
      test('${raw['expect']}: ${raw['text']}', () {
        final rule = VlmAnswerFilter.matchingRule(
          raw['text'] as String,
          task(raw['task']),
        );
        if (raw['expect'] == 'keep') {
          expect(rule, isNull, reason: 'dropped by $rule');
        } else {
          expect(rule, isNotNull);
          if (raw['category'] != null) {
            expect(category[rule], raw['category']);
          }
        }
      });
    }
  });

  group('shared grounding cases', () {
    for (final raw in (cases['grounding'] as List).cast<Map>()) {
      test('${raw['expect']}: ${raw['text']} ${raw['evidence']}', () {
        final evidence = (raw['evidence'] as List?)?.cast<String>().toSet();
        final rule = VlmAnswerFilter.matchingRule(
          raw['text'] as String,
          task(raw['task']),
          null,
          evidence,
        );
        if (raw['expect'] == 'keep') {
          expect(rule, isNull, reason: 'dropped by $rule');
        } else {
          expect(rule, 'grounding_${raw['class']}');
        }
        if (raw['mentions'] != null) {
          expect(
            VlmAnswerFilter.mentions(raw['text'] as String),
            (raw['mentions'] as List).cast<String>(),
          );
        }
      });
    }
  });

  group('shared answer cases', () {
    for (final raw in (cases['answers'] as List).cast<Map>()) {
      test('${raw['task']}: ${raw['text']}', () {
        final filtered = VlmAnswerFilter.clean(
          raw['text'] as String,
          task(raw['task']),
        );
        expect(
          VlmAnswerFilter.spoken(filtered, task(raw['task'])),
          raw['spoken'],
        );
        expect(filtered.dropped, raw['dropped']);
      });
    }
  });

  test('an unreadable rules file withholds every answer', () async {
    final good = VlmFilterRules.current;
    addTearDown(() => VlmFilterRules.current = good);
    expect(
      () => VlmFilterRules.parse('{"schema": 2}'),
      throwsA(isA<FormatException>()),
    );
    final fallback = await VlmFilterRules.load(_MissingBundle());
    expect(fallback.fallback, isTrue);
    final result = VlmAnswerFilter.clean(
      'Справа стоит машина.',
      VlmTask.describe,
    );
    expect(result.text, isNull);
    expect(
      VlmAnswerFilter.spoken(result, VlmTask.describe),
      'Описание недоступно',
    );
  });

  test('filter latency is small enough to measure per answer', () {
    const answer =
        'На снимке тротуар, слева припаркован автомобиль. Путь впереди '
        'свободен. Справа дерево, у входа скамейка. До двери 3 метра.';
    final watch = Stopwatch()..start();
    for (var i = 0; i < 200; i++) {
      VlmAnswerFilter.clean(answer, VlmTask.describe);
    }
    // Generous bound for CI; the phone figure comes from
    // tool/vlm_filter_benchmark.dart.
    expect(watch.elapsedMilliseconds / 200, lessThan(20));
  });

  test('drops movement advice and free-path claims, keeps the scene', () {
    expect(
      describe(
        'На снимке тротуар, слева припаркован автомобиль. '
        'Путь впереди свободен. Можно идти прямо.',
      ),
      'На снимке тротуар, слева припаркован автомобиль.',
    );
    expect(describe('Поверните налево и идите к двери.'), isNull);
    expect(describe('Пешеходный переход безопасен для перехода.'), isNull);
    expect(describe('Переходить безопасно, машин нет.'), isNull);
  });

  test('drops distance claims in descriptions, including words', () {
    final result = VlmAnswerFilter.clean(
      'На снимке дверь. До неё около 3 м. Столб в двух метрах.',
      VlmTask.describe,
    );
    expect(result.text, 'На снимке дверь.');
    expect(result.droppedRules, [
      'distance_number_unit',
      'distance_number_unit',
    ]);
    final words = VlmAnswerFilter.clean(
      'В нескольких шагах скамейка. Справа вход в метро.',
      VlmTask.describe,
    );
    expect(words.text, 'Справа вход в метро.');
    expect(words.dropped, 1);
  });

  test('a description past three sentences is cut, a rule named first', () {
    final result = VlmAnswerFilter.clean(
      'Слева стул. Справа стол. Впереди дверь. До неё 2 метра. Сзади окно.',
      VlmTask.describe,
    );
    expect(result.text, 'Слева стул. Справа стол. Впереди дверь.');
    expect(result.droppedRules, ['distance_number_unit', 'sentence_limit']);
  });

  test('word boundaries work for Cyrillic', () {
    for (final safe in [
      'На снимке параметры на табло и диаметр трубы.',
      'Человек шагает по тротуару.',
      'На снимке 12 мая на афише.',
      'Дорога поворачивает направо.',
    ]) {
      expect(describe(safe), safe);
    }
  });

  test('quoted sign text is data, not advice', () {
    const sign = 'Над дверью табличка «Выход. Идите направо».';
    expect(describe(sign), sign);
    expect(
      VlmAnswerFilter.clean(
        'Слева вывеска «Аптека 50 м». Справа надпись "Стоянка".',
        VlmTask.read,
      ).text,
      'Слева вывеска «Аптека 50 м». Справа надпись "Стоянка".',
    );
  });

  test('distances on signs are kept when reading, advice is not', () {
    expect(
      VlmAnswerFilter.clean('На табличке: выход 20 м.', VlmTask.read).text,
      'На табличке: выход 20 м.',
    );
    expect(
      VlmAnswerFilter.clean(
        'Автобус номер 32. Можно переходить.',
        VlmTask.bus,
      ).text,
      'Автобус номер 32.',
    );
  });

  test('offline OCR wording passes unchanged', () {
    const ocr = 'Без интернета прочитано: «Аптека 24». «Дәріхана».';
    expect(VlmAnswerFilter.clean(ocr, VlmTask.read).text, ocr);
  });

  test('sentence splitting keeps decimals and quoted periods together', () {
    expect(VlmAnswerFilter.sentences('Цена 2.5 тенге. «Вход. Выход» рядом!'), [
      'Цена 2.5 тенге.',
      '«Вход. Выход» рядом!',
    ]);
  });
}

class _MissingBundle extends CachingAssetBundle {
  @override
  Future<ByteData> load(String key) => Future.error(FlutterError('missing'));
}
