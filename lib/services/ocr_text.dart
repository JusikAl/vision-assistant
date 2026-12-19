import 'dart:math' as math;

/// One text line found on the picture, in picture pixels: centre, size along
/// and across the text, and the text's [angle] in degrees clockwise.
class OcrLine {
  const OcrLine(
    this.text, {
    this.cx = 0,
    this.cy = 0,
    this.width = 0,
    this.height = 0,
    this.angle = 0,
  });

  /// From the native reply (OcrEngine.kt); null for a malformed or empty line.
  static OcrLine? fromMap(Object? raw) {
    if (raw is! Map || raw['text'] is! String) return null;
    final text = (raw['text'] as String).trim();
    double number(String key) => (raw[key] as num?)?.toDouble() ?? 0;
    return text.isEmpty
        ? null
        : OcrLine(
            text,
            cx: number('cx'),
            cy: number('cy'),
            width: number('width'),
            height: number('height'),
            angle: number('angle'),
          );
  }

  final String text;
  final double cx, cy, width, height, angle;
}

/// Turns recognized lines into words for speech. tool/ocr/ocr_bench.py has
/// the same rules; test/fixtures/ocr_text_cases.json checks both.
abstract final class OcrText {
  /// Letters that look the same in print. The recognizer knows all three
  /// alphabets and mixes them inside a word («АПТЕКА» with a Greek «П»),
  /// which a Russian voice spells out or misreads.
  static const _greek = {
    'Α': 'А', 'Β': 'В', 'Γ': 'Г', 'Ε': 'Е', 'Η': 'Н', 'Ι': 'І', 'Κ': 'К',
    'Λ': 'Л', 'Μ': 'М', 'Ο': 'О', 'Π': 'П', 'Ρ': 'Р', 'Τ': 'Т', 'Υ': 'У',
    'Φ': 'Ф', 'Χ': 'Х', 'α': 'а', 'γ': 'у', 'ε': 'е', 'κ': 'к', 'ν': 'у',
    'ο': 'о', 'π': 'п', 'ρ': 'р', 'τ': 'т', 'φ': 'ф', 'χ': 'х', //
  };
  static const _latinAlike = {
    'A': 'А', 'B': 'В', 'C': 'С', 'E': 'Е', 'H': 'Н', 'I': 'І', 'K': 'К',
    'M': 'М', 'O': 'О', 'P': 'Р', 'T': 'Т', 'X': 'Х', 'Y': 'У', 'a': 'а',
    'c': 'с', 'e': 'е', 'i': 'і', 'k': 'к', 'o': 'о', 'p': 'р', 'x': 'х',
    'y': 'у', //
  };

  /// Other Latin letters seen inside Russian words («Oстoroжnо»): the
  /// recognizer writes the sound. Used only in a word that is Cyrillic.
  static const _latinSound = {'n': 'н', 'r': 'р', 's': 'с', 'z': 'з', 'm': 'м'};
  static final _cyrillicAlike = {
    for (final e in _latinAlike.entries) e.value: e.key,
  };

  static final _letters = RegExp(r'\p{L}+', unicode: true);
  static final _latin = RegExp('[a-zA-Z]');
  static final _cyrillic = RegExp(r'\p{Script=Cyrillic}', unicode: true);
  static final _digit = RegExp('[0-9]');

  static String _map(String word, Map<String, String> table) =>
      word.split('').map((c) => table[c] ?? c).join();

  /// One alphabet per word. Letters that exist in only one alphabet decide.
  /// Without any, a word in Latin letters («KACCA», «12A») becomes Cyrillic
  /// next to a digit, as on local buses, or among Cyrillic words; alone it may
  /// be a brand and stays. A word fully in Cyrillic is never changed. [row]:
  /// everything written in the same row, when [line] is a part of it.
  static String clean(String line, {String? row}) {
    String plain(String text) => _map(
      text.replaceAll(RegExp('[«»"“”„]'), ''),
      _greek,
    ).replaceAll(RegExp(r'\s+'), ' ').trim();
    final text = plain(line);
    int own(String word, RegExp script, Map<String, String> alike) => word
        .split('')
        .where((c) => script.hasMatch(c) && !alike.containsKey(c))
        .length;
    (int, int) votes(String word) =>
        (own(word, _cyrillic, _cyrillicAlike), own(word, _latin, _latinAlike));
    var cyrillicWords = 0, latinWords = 0;
    for (final match in _letters.allMatches(row == null ? text : plain(row))) {
      final word = match[0]!;
      final (cyrillic, latin) = votes(word);
      if (!_latin.hasMatch(word) || (cyrillic > 0 && cyrillic >= latin)) {
        cyrillicWords++;
      } else if (latin > cyrillic) {
        latinWords++;
      }
    }
    return text.replaceAllMapped(_letters, (match) {
      final word = match[0]!;
      if (!_latin.hasMatch(word)) return word;
      final (cyrillic, latin) = votes(word);
      if (latin > cyrillic) return _map(word, _cyrillicAlike);
      if (cyrillic > 0) return _map(_map(word, _latinAlike), _latinSound);
      final nearDigit =
          (match.start > 0 && _digit.hasMatch(text[match.start - 1])) ||
          (match.end < text.length && _digit.hasMatch(text[match.end]));
      final toCyrillic =
          nearDigit ||
          cyrillicWords > 0 ||
          (_cyrillic.hasMatch(word) && latinWords == 0);
      return toCyrillic ? _map(word, _latinAlike) : word;
    });
  }

  /// Reading order: rows from top to bottom along the text's own direction,
  /// each from left to right.
  static List<List<OcrLine>> rows(List<OcrLine> lines) {
    if (lines.isEmpty) return const [];
    final angles = [for (final line in lines) line.angle]..sort();
    final t = angles[angles.length ~/ 2] * math.pi / 180;
    double across(OcrLine l) => l.cy * math.cos(t) - l.cx * math.sin(t);
    double along(OcrLine l) => l.cx * math.cos(t) + l.cy * math.sin(t);
    final rows = <List<OcrLine>>[];
    for (final line in [
      ...lines,
    ]..sort((a, b) => across(a).compareTo(across(b)))) {
      final row = rows
          .where(
            (r) =>
                (across(r.first) - across(line)).abs() <
                0.5 * math.min(r.first.height, line.height),
          )
          .firstOrNull;
      row == null ? rows.add([line]) : row.add(line);
    }
    for (final row in rows) {
      row.sort((a, b) => along(a).compareTo(along(b)));
    }
    return rows;
  }

  /// Phrases in reading order, cleaned. Parts of one row closer together than
  /// the letters are high are one phrase («АПТЕКА» + «24»); wider apart they
  /// are different signs.
  static List<String> phrases(List<OcrLine> lines) {
    final result = <String>[];
    for (final row in rows(lines)) {
      final parts = [row.first.text];
      for (var i = 1; i < row.length; i++) {
        final a = row[i - 1], b = row[i];
        final centres = math.sqrt(
          math.pow(a.cx - b.cx, 2) + math.pow(a.cy - b.cy, 2),
        );
        final gap = centres - (a.width + b.width) / 2;
        if (gap < math.min(a.height, b.height)) {
          parts.last = '${parts.last} ${b.text}';
        } else {
          parts.add(b.text);
        }
      }
      final whole = parts.join(' ');
      for (final part in parts) {
        final text = clean(part, row: whole);
        if (text.isNotEmpty) result.add(text);
      }
    }
    return result;
  }

  static const _maxSpoken = 480;

  /// «Прочитано: «Аптека 24». «Дәріхана».»
  static String spokenText(List<OcrLine> lines) {
    final parts = <String>[];
    var length = 0;
    for (final phrase in phrases(lines)) {
      final left = _maxSpoken - length;
      if (phrase.length > left) {
        // One very long line is cut at a word, not left out.
        if (parts.isEmpty) {
          final cut = phrase.substring(0, left);
          final space = cut.lastIndexOf(' ');
          parts.add('«${space > 0 ? cut.substring(0, space) : cut}»');
        }
        break;
      }
      parts.add('«$phrase»');
      length += phrase.length + 4;
    }
    return parts.isEmpty
        ? 'Текста не видно.'
        : 'Прочитано: ${parts.join('. ')}.';
  }

  static final _route = RegExp(r'^\d{1,3}[а-яА-Яa-zA-Z]?$');

  /// Largest short token with digits, e.g. "32", "12А", "141".
  static String spokenBus(List<OcrLine> lines) {
    String? best;
    var height = -1.0;
    for (final line in lines) {
      for (final token in clean(line.text).split(' ')) {
        final number = token.replaceAll(RegExp(r'^[№#]|[.,:;]$'), '');
        if (_route.hasMatch(number) && line.height > height) {
          best = number;
          height = line.height;
        }
      }
    }
    return best == null
        ? 'Номер автобуса не виден.'
        : 'Похоже, автобус номер $best, проверьте.';
  }
}
