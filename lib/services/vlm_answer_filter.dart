import 'vlm_service.dart' show VlmTask;

/// Result of [VlmAnswerFilter.clean].
class FilteredAnswer {
  const FilteredAnswer(this.text, this.dropped);

  /// Remaining answer, or null when no sentence was safe to speak.
  final String? text;

  /// Sentences removed for movement advice or distance claims.
  final int dropped;
}

/// One programmatic gate for every spoken model answer, whichever backend
/// produced it: Claude through the website, Qwen3-VL on the PC server, or
/// offline OCR. The prompts already forbid directions and distances; this
/// enforces it on the phone, the same rules as `checked_description` in
/// backend/vlm_service.py.
///
/// A sentence that gives movement advice ("путь свободен", "идите") or claims
/// a distance ("в двух метрах") is dropped whole, never reworded. Text in
/// quotes is what a sign says, not the model's advice, and is exempt.
class VlmAnswerFilter {
  const VlmAnswerFilter._();

  // Letters, for word boundaries: Dart's \b only knows ASCII word characters.
  static const _l = r'a-zа-яёәғқңөұүһі';

  static RegExp _re(String pattern) =>
      RegExp(pattern, caseSensitive: false, unicode: true);

  static final _advice = <RegExp>[
    _re(
      r'(?:путь|проход|дорога|проезд|тротуар|переход)[^.!?]{0,35}'
      r'(?:свобод|безопас)',
    ),
    _re(
      '(?<![$_l])(?:иди|идите|пройди|пройдите|шагни|шагните|поверни|'
      'поверните|поворачивайте|двигайтесь|переходи|переходите|перейдите|'
      'обойдите|сверните)(?![$_l])',
    ),
    _re(
      r'(?:можно|безопасно)\s+(?:спокойно\s+)?'
      r'(?:идти|пройти|двигаться|переходить|перейти|продолжать)',
    ),
    _re(
      r'(?:идти|пройти|двигаться|переходить|перейти)\s+(?:можно\s+)?'
      r'безопасно',
    ),
  ];

  static final _distance = <RegExp>[
    _re('\\d+(?:[.,]\\d+)?\\s*(?:м|км|см)(?![$_l])'),
    _re('(?<![$_l])(?:санти|кило)?метр(?:а|ах|ов|е|ом|ами)?(?![$_l])'),
    _re('(?<![$_l])шаг(?:а|ов|ах|е)(?![$_l])'),
  ];

  static final _quoted = RegExp(r'«[^«»]*»|"[^"]*"|“[^“”]*”|„[^„“]*“');

  /// Removes unsafe sentences. Signs often show distances ("Аптека 50 м"),
  /// so distance rules apply only to scene descriptions.
  static FilteredAnswer clean(String text, VlmTask task) {
    final rules = [..._advice, if (task == VlmTask.describe) ..._distance];
    final kept = <String>[];
    var dropped = 0;
    for (final sentence in sentences(text)) {
      final own = sentence.replaceAll(_quoted, ' ');
      if (rules.any((rule) => rule.hasMatch(own))) {
        dropped++;
      } else {
        kept.add(sentence);
      }
    }
    return FilteredAnswer(kept.isEmpty ? null : kept.join(' '), dropped);
  }

  /// Splits on . ! ? … followed by a space, never inside «quotes».
  static List<String> sentences(String text) {
    final clean = text.replaceAll(RegExp(r'\s+'), ' ').trim();
    final result = <String>[];
    var depth = 0, start = 0;
    var straight = false;
    for (var i = 0; i < clean.length; i++) {
      final c = clean[i];
      if (c == '«') {
        depth++;
      } else if (c == '»' && depth > 0) {
        depth--;
      } else if (c == '"') {
        straight = !straight;
      } else if (depth == 0 && !straight && '.!?…'.contains(c)) {
        var end = i + 1;
        while (end < clean.length && '.!?…'.contains(clean[end])) {
          end++;
        }
        if (end == clean.length || clean[end] == ' ') {
          result.add(clean.substring(start, end).trim());
          start = end;
          i = end - 1;
        }
      }
    }
    final tail = clean.substring(start).trim();
    if (tail.isNotEmpty) result.add(tail);
    return result.where((s) => s.isNotEmpty).toList();
  }
}
