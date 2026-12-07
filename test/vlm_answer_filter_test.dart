import 'package:flutter_test/flutter_test.dart';
import 'package:navisense/services/vlm_answer_filter.dart';
import 'package:navisense/services/vlm_service.dart';

void main() {
  String? describe(String text) =>
      VlmAnswerFilter.clean(text, VlmTask.describe).text;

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
      'На снимке дверь. До неё около 3 м. Столб в двух метрах. '
      'В нескольких шагах скамейка. Справа вход в метро.',
      VlmTask.describe,
    );
    expect(result.text, 'На снимке дверь. Справа вход в метро.');
    expect(result.dropped, 3);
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
