import '../core/vlm_filter_rules.dart';
import 'vlm_service.dart' show VlmTask;

/// Result of [VlmAnswerFilter.clean].
class FilteredAnswer {
  const FilteredAnswer(this.text, this.dropped, {this.droppedRules = const []});

  /// Remaining answer, or null when no sentence was safe to speak.
  final String? text;

  /// Sentences removed for movement advice, safety claims or distances.
  final int dropped;

  /// Rule id that removed each dropped sentence, in order.
  final List<String> droppedRules;
}

/// One programmatic gate for every spoken model answer, whichever backend
/// produced it: Claude through the website or Qwen3-VL on the PC server. (Text
/// read on the phone only quotes signs, see TextReader.) It runs on the phone
/// right before speech, so no model
/// instruction is trusted to keep directions, "path is clear" claims or
/// distances out of what the user hears.
///
/// The rules live in assets/config/vlm_filter_rules.json, read also by the
/// Python copy (backend/vlm_answer_filter.py) that evaluates the filter on
/// collected answers; test/fixtures/vlm_filter_cases.json is shared by the
/// Dart and Python tests. Each sentence is lower-cased, "ё" becomes "е", text
/// in quotes (what a sign says) is set aside, and the sentence is dropped
/// whole if any rule matches, never reworded. Only the first
/// [VlmFilterRules.sentenceLimit] sentences of an answer count (descriptions:
/// 3, as the prompts ask); a streamed answer counts them where it is built.
class VlmAnswerFilter {
  const VlmAnswerFilter._();

  static String normalize(String text) =>
      text.toLowerCase().replaceAll('ё', 'е');

  /// Lower case, "ё" -> "е", quoted text (what a sign says) set aside.
  static String _own(String sentence, VlmFilterRules r) {
    final own = normalize(sentence);
    final quoted = r.quoted;
    return quoted == null ? own : own.replaceAll(quoted, ' ');
  }

  /// Detector classes [sentence] says are there: every class of the
  /// grounding section, outside negated clauses ("людей нет") and quotes.
  static List<String> mentions(String sentence, [VlmFilterRules? rules]) => [
    for (final c in _classes(
      sentence,
      rules ?? VlmFilterRules.current,
      checked: false,
    ))
      c.name,
  ];

  /// [checked]: only before a mention of the far background, which covers
  /// the rest of the sentence («На заднем плане — фигура человека»), and not
  /// in a clause about a body part, a shadow or a picture («нога человека»).
  static List<VlmGroundedClass> _classes(
    String sentence,
    VlmFilterRules r, {
    required bool checked,
  }) {
    final grounding = r.grounding;
    if (grounding == null) return const [];
    final found = <VlmGroundedClass>[];
    for (final clause in _own(sentence, r).split(grounding.clauseSplit)) {
      if (checked && (grounding.far?.hasMatch(clause) ?? false)) break;
      if (grounding.negation.hasMatch(clause)) continue;
      if (checked && (grounding.unverifiable?.hasMatch(clause) ?? false)) {
        continue;
      }
      for (final c in grounding.classes) {
        if (!found.contains(c) && c.regex.hasMatch(clause)) found.add(c);
      }
    }
    return found;
  }

  /// Verified classes [sentence] names that the detector did not see: neither
  /// the class nor a related one ([VlmGroundedClass.also]) is in [evidence]
  /// (the detector classes seen on the frame). Empty without evidence (null:
  /// no detector data) or for a task the check does not cover.
  static List<String> unsupported(
    String sentence,
    Set<String>? evidence,
    VlmTask task, [
    VlmFilterRules? rules,
  ]) {
    final r = rules ?? VlmFilterRules.current;
    final grounding = r.grounding;
    if (evidence == null ||
        grounding == null ||
        !grounding.tasks.contains(task.name)) {
      return const [];
    }
    return [
      for (final c in _classes(sentence, r, checked: true))
        if (c.verify &&
            !evidence.contains(c.name) &&
            !c.also.any(evidence.contains))
          c.name,
    ];
  }

  /// Id of the first rule that removes [sentence] for [task], or null. With
  /// [evidence], a description naming an object the detector did not see is
  /// removed as `grounding_<class>`.
  static String? matchingRule(
    String sentence,
    VlmTask task, [
    VlmFilterRules? rules,
    Set<String>? evidence,
  ]) {
    final r = rules ?? VlmFilterRules.current;
    final own = _own(sentence, r);
    for (final rule in r.active(task.name)) {
      if (rule.regex.hasMatch(own)) return rule.id;
    }
    final missing = unsupported(sentence, evidence, task, r);
    return missing.isEmpty ? null : 'grounding_${missing.first}';
  }

  /// Removes unsafe sentences. Signs often show distances ("Аптека 50 м"),
  /// so distance rules apply only to scene descriptions. [evidence]: the
  /// detector classes seen on the frame, for the grounding check. Sentences
  /// past the task's sentence limit are dropped too, reported under the rule
  /// that matches them or else as [VlmFilterRules.sentenceLimitRule].
  static FilteredAnswer clean(
    String text,
    VlmTask task, [
    VlmFilterRules? rules,
    Set<String>? evidence,
  ]) {
    final r = rules ?? VlmFilterRules.current;
    final limit = r.sentenceLimit(task.name);
    final kept = <String>[];
    final droppedRules = <String>[];
    final parts = sentences(text);
    for (var i = 0; i < parts.length; i++) {
      final sentence = parts[i];
      // A rule that matches is reported first, for the evaluation.
      final rule =
          matchingRule(sentence, task, r, evidence) ??
          (limit != null && i >= limit
              ? VlmFilterRules.sentenceLimitRule
              : null);
      if (rule == null) {
        kept.add(sentence);
      } else {
        droppedRules.add(rule);
      }
    }
    return FilteredAnswer(
      kept.isEmpty ? null : kept.join(' '),
      droppedRules.length,
      droppedRules: List.unmodifiable(droppedRules),
    );
  }

  /// What is spoken. A description always starts with "На снимке" (added
  /// here, in code, not by the model's instructions) so the user does not take
  /// it for the present moment; when every sentence was removed it is
  /// "Описание недоступно". Other tasks: the remaining text, or null.
  static String? spoken(
    FilteredAnswer filtered,
    VlmTask task, [
    VlmFilterRules? rules,
  ]) {
    final r = rules ?? VlmFilterRules.current;
    final text = filtered.text;
    if (task != VlmTask.describe) return text;
    if (text == null) return r.unavailable;
    if (r.prefixPattern.hasMatch(normalize(text))) return text;
    final first = text.split(' ').first;
    if (first.length > 1 &&
        first == first.toUpperCase() &&
        first != first.toLowerCase()) {
      return '${r.prefix}$text'; // an acronym keeps its case
    }
    return '${r.prefix}${text[0].toLowerCase()}${text.substring(1)}';
  }

  /// Splits on . ! ? … followed by a space, never inside «quotes».
  /// backend/vlm_answer_filter.py `sentences` is the same algorithm.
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
