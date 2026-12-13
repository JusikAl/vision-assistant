import 'dart:convert';
import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart' show AssetBundle;

/// One rule of `assets/config/vlm_filter_rules.json`.
@immutable
class VlmFilterRule {
  const VlmFilterRule(this.id, this.category, this.regex);
  final String id, category;
  final RegExp regex;
}

/// One class of the grounding check: the detector class and the words that
/// name it in Russian. [verify] false: counted by the evaluation only.
/// [also]: detector classes that support a mention too («машина» for a box
/// the detector called a truck).
@immutable
class VlmGroundedClass {
  const VlmGroundedClass(
    this.name,
    this.verify,
    this.regex, [
    this.also = const {},
  ]);
  final String name;
  final bool verify;
  final RegExp regex;
  final Set<String> also;
}

/// The "grounding" section: a description sentence naming an object the
/// detector did not see on the frame is dropped (VlmAnswerFilter.unsupported).
@immutable
class VlmGrounding {
  const VlmGrounding({
    required this.tasks,
    required this.clauseSplit,
    required this.negation,
    required this.classes,
    this.far,
    this.unverifiable,
  });
  final Set<String> tasks;
  final RegExp clauseSplit, negation;

  /// A clause about the far background («вдали», «на заднем плане») is not
  /// checked: the detector misses small distant objects.
  final RegExp? far;

  /// A clause about a body part, a shadow, a reflection or a picture («нога
  /// человека», «изображение руки») is not checked: the detector sees whole
  /// people only.
  final RegExp? unverifiable;
  final List<VlmGroundedClass> classes;
}

/// Rules of the VLM answer filter, read from the file that the Python copy
/// (backend/vlm_answer_filter.py) and the evaluation scripts read too.
@immutable
class VlmFilterRules {
  const VlmFilterRules({
    required this.rules,
    required this.categoryTasks,
    required this.quoted,
    required this.prefix,
    required this.prefixPattern,
    required this.unavailable,
    this.grounding,
    this.maxSentences = const {},
    this.fallback = false,
  });

  static const assetPath = 'assets/config/vlm_filter_rules.json';

  final List<VlmFilterRule> rules;

  /// Category -> task names ("describe", "read", "bus") it applies to.
  final Map<String, Set<String>> categoryTasks;
  final RegExp? quoted;
  final String prefix, unavailable;
  final RegExp prefixPattern;

  /// Check against the detector after generation; null when the file has none.
  final VlmGrounding? grounding;

  /// Task name -> how many sentences of an answer are considered; later
  /// ones are dropped as [sentenceLimitRule]. A task not listed: all.
  final Map<String, int> maxSentences;

  /// Rule id of a sentence past [sentenceLimit].
  static const sentenceLimitRule = 'sentence_limit';

  int? sentenceLimit(String task) => maxSentences[task];

  /// The bundled rules could not be read: every answer is withheld, since an
  /// unfiltered answer must never be spoken.
  final bool fallback;

  static String expand(String pattern, Map<String, String> macros) {
    for (var pass = 0; pass < 4; pass++) {
      final previous = pattern;
      for (final MapEntry(:key, :value) in macros.entries) {
        pattern = pattern.replaceAll('{$key}', value);
      }
      if (pattern == previous) return pattern;
    }
    throw FormatException('Macro expansion does not terminate: $pattern');
  }

  static RegExp _re(String pattern) => RegExp(pattern, unicode: true);

  factory VlmFilterRules.fromJson(Map<String, dynamic> json) {
    if (json['schema'] != 1) {
      throw FormatException('Unsupported filter rules ${json['schema']}');
    }
    final macros = {
      for (final e in (json['macros'] as Map? ?? const {}).entries)
        e.key as String: e.value as String,
    };
    final tasks = {
      for (final e in (json['categories'] as Map).entries)
        e.key as String: Set<String>.unmodifiable(
          ((e.value as Map)['tasks'] as List).cast<String>(),
        ),
    };
    final rules = [
      for (final raw in (json['rules'] as List).cast<Map>())
        VlmFilterRule(
          raw['id'] as String,
          raw['category'] as String,
          _re(expand(raw['pattern'] as String, macros)),
        ),
    ];
    for (final rule in rules) {
      if (!tasks.containsKey(rule.category)) {
        throw FormatException('Rule ${rule.id}: unknown ${rule.category}');
      }
    }
    final quoted = json['exempt_quoted'] as String?;
    final rawGrounding = json['grounding'] as Map?;
    final grounding = rawGrounding == null
        ? null
        : VlmGrounding(
            tasks: Set<String>.unmodifiable(
              (rawGrounding['tasks'] as List).cast<String>(),
            ),
            clauseSplit: _re(
              expand(rawGrounding['clause_split'] as String, macros),
            ),
            negation: _re(expand(rawGrounding['negation'] as String, macros)),
            far: rawGrounding['far'] == null
                ? null
                : _re(expand(rawGrounding['far'] as String, macros)),
            unverifiable: rawGrounding['unverifiable'] == null
                ? null
                : _re(expand(rawGrounding['unverifiable'] as String, macros)),
            classes: List.unmodifiable([
              for (final e in (rawGrounding['classes'] as Map).entries)
                VlmGroundedClass(
                  e.key as String,
                  (e.value as Map)['verify'] == true,
                  _re(expand((e.value as Map)['pattern'] as String, macros)),
                  Set<String>.unmodifiable(
                    ((e.value as Map)['also'] as List? ?? const [])
                        .cast<String>(),
                  ),
                ),
            ]),
          );
    final maxSentences = <String, int>{
      for (final e in (json['max_sentences'] as Map? ?? const {}).entries)
        if (!(e.key as String).startsWith('_')) e.key as String: e.value as int,
    };
    for (final MapEntry(:key, :value) in maxSentences.entries) {
      if (!const {'describe', 'read', 'bus'}.contains(key) || value < 1) {
        throw FormatException('max_sentences: bad entry $key=$value');
      }
    }
    return VlmFilterRules(
      rules: List.unmodifiable(rules),
      categoryTasks: Map.unmodifiable(tasks),
      quoted: quoted == null ? null : _re(quoted),
      prefix: json['prefix'] as String,
      prefixPattern: _re(expand(json['prefix_pattern'] as String, macros)),
      unavailable: json['unavailable'] as String,
      grounding: grounding,
      maxSentences: Map.unmodifiable(maxSentences),
    );
  }

  factory VlmFilterRules.parse(String text) =>
      VlmFilterRules.fromJson(jsonDecode(text) as Map<String, dynamic>);

  /// Matches every sentence: nothing unfiltered is ever spoken.
  static final VlmFilterRules _fallback = VlmFilterRules(
    rules: [VlmFilterRule('rules_unavailable', 'all', RegExp(''))],
    categoryTasks: const {
      'all': {'describe', 'read', 'bus'},
    },
    quoted: null,
    prefix: 'На снимке: ',
    prefixPattern: RegExp(r'^на (?:снимке|момент съемки)'),
    unavailable: 'Описание недоступно',
    fallback: true,
  );

  static VlmFilterRules? _current;
  static VlmFilterRules get current => _current ??= _readLocalFile();
  static set current(VlmFilterRules value) => _current = value;

  static Future<VlmFilterRules> load(AssetBundle bundle) async {
    try {
      return _current = VlmFilterRules.parse(
        await bundle.loadString(assetPath, cache: false),
      );
    } catch (error) {
      debugPrint('VLM FILTER RULES unreadable, withholding answers: $error');
      return _current = _fallback;
    }
  }

  static VlmFilterRules _readLocalFile() {
    try {
      return VlmFilterRules.parse(File(assetPath).readAsStringSync());
    } catch (_) {
      return _fallback;
    }
  }

  List<VlmFilterRule> active(String task) => [
    for (final rule in rules)
      if (categoryTasks[rule.category]?.contains(task) == true) rule,
  ];
}
