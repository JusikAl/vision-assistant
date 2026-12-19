import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:navisense/services/ocr_text.dart';

void main() {
  // Shared with the PC benchmark (tool/ocr/test_ocr_text.py).
  final cases = jsonDecode(
    File('test/fixtures/ocr_text_cases.json').readAsStringSync(),
  ) as Map<String, dynamic>;

  group('one alphabet per word', () {
    for (final raw in cases['clean'] as List) {
      final c = raw as Map<String, dynamic>;
      test(c['note'], () {
        expect(OcrText.clean(c['text'] as String), c['expect']);
      });
    }
  });

  group('reading order', () {
    for (final raw in cases['phrases'] as List) {
      final c = raw as Map<String, dynamic>;
      test(c['note'], () {
        final lines = [
          for (final line in c['lines'] as List) OcrLine.fromMap(line)!,
        ];
        expect(OcrText.phrases(lines), c['phrases']);
      });
    }
  });

  OcrLine line(String text, double cy, {double height = 30}) =>
      OcrLine(text, cx: 200, cy: cy, width: 300, height: height);

  test('spoken text quotes every phrase', () {
    expect(
      OcrText.spokenText([
        line('Дәріхана. Қош келдіңіз', 200),
        line('АПТЕКА 24', 100),
      ]),
      'Прочитано: «АПТЕКА 24». «Дәріхана. Қош келдіңіз».',
    );
    expect(OcrText.spokenText(const []), 'Текста не видно.');
    expect(OcrText.spokenText([line('«»', 1)]), 'Текста не видно.');
  });

  test('a long text ends at a whole phrase, a long line at a word', () {
    final many = OcrText.spokenText([
      for (var i = 0; i < 40; i++) line('строка номер $i', 40.0 * i),
    ]);
    expect(many.length, lessThan(520));
    expect(many, endsWith('».'));
    final one = OcrText.spokenText([line('слово ' * 200, 1)]);
    expect(one.length, lessThan(520));
    expect(one, endsWith('слово».'));
  });

  test('bus number is the tallest short token with digits', () {
    expect(
      OcrText.spokenBus([
        line('Маршрут 32 Вокзал', 100, height: 20),
        line('12A', 200, height: 60), // Latin A
        line('2026', 300, height: 90),
      ]),
      'Похоже, автобус номер 12А, проверьте.',
    );
    expect(
      OcrText.spokenBus([line('№141', 1)]),
      'Похоже, автобус номер 141, проверьте.',
    );
    expect(OcrText.spokenBus([line('ВОКЗАЛ', 1)]), 'Номер автобуса не виден.');
  });

  test('malformed native lines are skipped', () {
    expect(OcrLine.fromMap({'text': '  '}), isNull);
    expect(OcrLine.fromMap({'score': 1}), isNull);
    expect(OcrLine.fromMap('x'), isNull);
    expect(OcrLine.fromMap({'text': ' А ', 'cx': 5})!.cx, 5);
  });
}
