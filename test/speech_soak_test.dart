// Long-run soak of the single speech manager in fake time (no device):
// 10 and 30 simulated minutes of camera frames every 60 ms with frequent
// P0-P3 warnings, VLM descriptions, command replies, injected TTS engine
// errors (onError without completion, as flutter_tts 4.2.5 on Android),
// hung utterances and slow microphone release.
//
// The same deterministic scenario runs against the new SafetyTtsService
// and the frozen pre-change copy (tool/bench/legacy_safety_tts_service.dart)
// and writes tool/bench/results/speech_soak.json. Assertions apply to the new
// implementation only. Speech duration is simulated at 14 chars/s; it is not
// an acoustic measurement.
import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:math' as math;

import 'package:flutter_test/flutter_test.dart';
import 'package:flutter_tts/flutter_tts.dart';
import 'package:navisense/services/safety_diagnostics.dart';
import 'package:navisense/services/safety_tts_service.dart';

import '../tool/bench/legacy_safety_tts_service.dart';

class Utterance {
  Utterance(this.text, this.requestedMs);
  final String text;
  final int requestedMs;
  int? startMs, endMs;
  double reached = 0; // characters spoken
  bool ok = false, fault = false;
  final completer = Completer<dynamic>();
}

class SimTts extends FlutterTts {
  SimTts(this.rng, this.nowMs, {this.errorRate = .01, this.hangRate = .003});
  final math.Random rng;
  final int Function() nowMs;
  final double errorRate, hangRate;
  static const charsPerSecond = 14.0;
  final utterances = <Utterance>[];
  Utterance? current;
  Timer? _timer;
  int overlaps = 0, errors = 0, hangs = 0;

  @override
  Future<dynamic> setLanguage(String language) async => 1;
  @override
  Future<dynamic> get getVoices async => [
    {'name': 'local', 'locale': 'ru-RU', 'network_required': '0'},
  ];
  @override
  Future<dynamic> setVoice(Map<String, String> voice) async => 1;
  @override
  Future<dynamic> setQueueMode(int queueMode) async => 1;
  @override
  Future<void> setAudioAttributesForNavigation() async {}
  @override
  Future<dynamic> setSpeechRate(double rate) async => 1;
  @override
  Future<dynamic> setPitch(double pitch) async => 1;
  @override
  Future<dynamic> setVolume(double volume) async => 1;
  @override
  Future<dynamic> awaitSpeakCompletion(bool awaitCompletion) async => 1;

  @override
  Future<dynamic> speak(String text, {bool focus = false}) {
    final previous = current;
    if (previous != null && previous.endMs == null && !previous.fault) {
      overlaps++;
    }
    final u = Utterance(text, nowMs());
    utterances.add(u);
    current = u;
    _timer?.cancel();
    final roll = rng.nextDouble();
    if (roll < errorRate) {
      errors++;
      u.fault = true;
      _timer = Timer(const Duration(milliseconds: 300), () {
        if (identical(current, u)) errorHandler?.call('sim engine error');
      });
    } else if (roll < errorRate + hangRate) {
      hangs++;
      u.fault = true; // started, then never progresses nor completes
      _timer = Timer(const Duration(milliseconds: 60), () {
        if (!identical(current, u)) return;
        u.startMs = nowMs();
        startHandler?.call();
      });
    } else {
      _timer = Timer(const Duration(milliseconds: 60), () {
        if (!identical(current, u)) return;
        u.startMs = nowMs();
        startHandler?.call();
        _timer = Timer.periodic(const Duration(milliseconds: 100), (t) {
          if (!identical(current, u)) return t.cancel();
          u.reached = math.min(
            text.length.toDouble(),
            u.reached + charsPerSecond / 10,
          );
          final at = u.reached.floor();
          final word = text.lastIndexOf(' ', at > 0 ? at - 1 : 0) + 1;
          progressHandler?.call(text, word, at, '');
          if (u.reached >= text.length) {
            t.cancel();
            u.ok = true;
            u.endMs = nowMs();
            current = null;
            u.completer.complete(1);
          }
        });
      });
    }
    return u.completer.future;
  }

  @override
  Future<dynamic> stop() async {
    _timer?.cancel();
    final u = current;
    if (u != null) {
      u.endMs ??= nowMs();
      if (!u.completer.isCompleted) u.completer.complete(0);
    }
    current = null;
    return 1;
  }
}

class Episode {
  Episode(this.key, this.priority, this.startMs, this.endMs);
  final String key;
  final int priority, startMs, endMs;
}

class Message {
  Message(this.text, this.requestedMs, this.vlm);
  final String text;
  final int requestedMs;
  final bool vlm;
  int? doneMs;
}

double pct(List<num> v, double q) {
  if (v.isEmpty) return double.nan;
  final s = List.of(v)..sort();
  return s[math.min(s.length - 1, (s.length * q).floor())].toDouble();
}

const _sentences = [
  'Впереди тротуар, он свободен на несколько метров.',
  'Слева припаркованы автомобили.',
  'Справа вход в магазин со ступенькой.',
  'Чуть дальше пешеходный переход со светофором.',
  'У стены стоит скамейка.',
  'Над головой нет препятствий.',
  'Рядом проходит человек с собакой.',
];

Future<Map<String, Object?>> soak(
  WidgetTester tester, {
  required bool legacy,
  required int minutes,
  int seed = 42,
}) async {
  var nowMs = 0;
  final epoch = DateTime(2026);
  DateTime clock() => epoch.add(Duration(milliseconds: nowMs));
  final scenario = math.Random(seed); // identical for both implementations
  final faults = math.Random(seed + 1);
  final micRng = math.Random(seed + 2);
  final tts = SimTts(faults, () => nowMs);
  final diagnostics = SafetyDiagnostics(
    monotonicUs: () => nowMs * 1000,
    sink: (_) {},
  );
  late final void Function(List<SafetyAlert>) onFrame;
  late final Future<void> Function(String, Object?) speakMessage;
  late final Future<void> Function() dispose;
  late final Map<String, int> Function() sizes;
  var micDelays = 0, slowMic = 0;
  final slowMicAt = <int>[];
  Future<void> mic(bool speaking) async {
    if (!speaking) return;
    micDelays++;
    final slow = micRng.nextDouble() < .01;
    if (slow) {
      slowMic++;
      slowMicAt.add(nowMs);
    }
    await Future<void>.delayed(
      Duration(milliseconds: slow ? 3000 : micRng.nextInt(250)),
    );
  }

  if (legacy) {
    final s = LegacySafetyTtsService(
      tts: tts,
      clock: clock,
      diagnostics: diagnostics,
    );
    s.onSpeakingChanged = mic;
    onFrame = s.onFrame;
    speakMessage = (t, o) => s.speakMessage(t, owner: o);
    dispose = s.dispose;
    sizes = () => const {};
  } else {
    final s = SafetyTtsService(
      tts: tts,
      clock: clock,
      diagnostics: diagnostics,
    );
    s.onSpeakingChanged = mic;
    onFrame = s.onFrame;
    speakMessage = (t, o) => s.speakMessage(t, owner: o);
    dispose = s.dispose;
    sizes = () => s.debugSizes;
  }

  const classes = ['car', 'person', 'stairs', 'pole', 'bench'];
  const sides = ['left', 'center', 'right'];
  final objects = <String, (int, int)>{}; // key -> (priority, untilMs)
  final episodes = <Episode>[];
  final openSince = <String, int>{};
  final messages = <Message>[];
  final maxSizes = <String, int>{};
  var nextVlm = 15000 + scenario.nextInt(25000);
  var nextReply = 30000 + scenario.nextInt(60000);
  final end = minutes * 60000;
  var frames = 0;

  void closeEpisode(String key, int priority) {
    final start = openSince.remove(key);
    if (start != null) episodes.add(Episode(key, priority, start, nowMs));
  }

  while (nowMs < end) {
    nowMs += 60;
    await tester.pump(const Duration(milliseconds: 60));
    frames++;
    // Scene: a new obstacle about every 1.5 s, visible 1-6 s.
    if (scenario.nextDouble() < .04) {
      final key =
          '${classes[scenario.nextInt(5)]}:${sides[scenario.nextInt(3)]}';
      if (!objects.containsKey(key)) {
        final center = key.endsWith('center');
        final p = center
            ? (scenario.nextDouble() < .1 ? 4 : 3)
            : (key.startsWith('car') || key.startsWith('stairs') ? 2 : 1);
        objects[key] = (p, nowMs + 1000 + scenario.nextInt(5000));
      }
    }
    for (final entry in objects.entries.toList()) {
      if (entry.value.$2 <= nowMs) {
        objects.remove(entry.key);
        closeEpisode(entry.key, entry.value.$1);
      }
    }
    for (final entry in objects.entries) {
      openSince.putIfAbsent(entry.key, () => nowMs);
    }
    onFrame([
      for (final e in objects.entries)
        SafetyAlert(
          key: e.key,
          text: e.key,
          priority: e.value.$1,
          observedAt: clock(),
          identities: [
            '${e.key}:${e.value.$1}',
          ], // as SafetyService: per priority
        ),
    ]);
    if (nowMs >= nextVlm) {
      nextVlm = nowMs + 15000 + scenario.nextInt(25000);
      final count = 2 + scenario.nextInt(5);
      final text = [
        'Описание ${messages.length + 1}.',
        for (var i = 0; i < count; i++)
          _sentences[scenario.nextInt(_sentences.length)],
      ].join(' ');
      final m = Message(text, nowMs, true);
      messages.add(m);
      unawaited(speakMessage(text, #vlm).then((_) => m.doneMs = nowMs));
    }
    if (nowMs >= nextReply) {
      nextReply = nowMs + 30000 + scenario.nextInt(60000);
      final m = Message(
        'Команда выполнена ${messages.length + 1}.',
        nowMs,
        false,
      );
      messages.add(m);
      unawaited(speakMessage(m.text, null).then((_) => m.doneMs = nowMs));
    }
    for (final e in sizes().entries) {
      maxSizes[e.key] = math.max(maxSizes[e.key] ?? 0, e.value);
    }
  }
  for (final e in objects.entries) {
    closeEpisode(e.key, e.value.$1);
  }
  onFrame(const []);
  // Drain: no new input for 3 minutes; everything queued must finish.
  for (var i = 0; i < 3000; i++) {
    nowMs += 60;
    await tester.pump(const Duration(milliseconds: 60));
  }
  final pendingMessages = messages.where((m) => m.doneMs == null).length;

  // Critical (P0/P1) episodes: latency from first visibility to native start.
  final starts = <String, List<Utterance>>{};
  for (final u in tts.utterances) {
    if (u.startMs != null) starts.putIfAbsent(u.text, () => []).add(u);
  }
  final latencies = <int>[];
  final slowCases = <String>[], cutCases = <String>[];
  var missed = 0, missedFault = 0, cooldown = 0, critical = 0;
  for (final e in episodes.where(
    (e) => e.priority >= 3 && e.endMs - e.startMs >= 1000,
  )) {
    critical++;
    final spoken = starts[e.key] ?? const [];
    final during = spoken.where(
      (u) => u.startMs! >= e.startMs && u.startMs! <= e.endMs,
    );
    final cooling = spoken.any(
      (u) => u.startMs! < e.startMs && e.startMs - u.startMs! < 12000,
    );
    if (cooling) {
      cooldown++; // by design: same obstacle repeated within its cooldown
    } else if (during.isNotEmpty) {
      latencies.add(during.first.startMs! - e.startMs);
      if (during.first.startMs! - e.startMs > 2500) {
        final busy = tts.utterances
            .where(
              (u) =>
                  u.requestedMs < during.first.startMs! &&
                  (u.endMs ?? 1 << 40) > e.startMs,
            )
            .map(
              (u) =>
                  '${u.text.length > 20 ? u.text.substring(0, 20) : u.text}@${u.requestedMs - e.startMs}..${(u.endMs ?? -1) - e.startMs}${u.fault ? "!" : ""}',
            );
        slowCases.add(
          '${e.key} p${e.priority} lat=${during.first.startMs! - e.startMs}: ${busy.join(' | ')}',
        );
      }
    } else if (tts.utterances.any(
      (u) =>
          u.fault &&
          u.requestedMs <= e.endMs &&
          (u.endMs ?? 1 << 40) >= e.startMs - 8000,
    )) {
      missedFault++;
    } else {
      missed++;
      final busy = tts.utterances
          .where(
            (u) =>
                u.requestedMs <= e.endMs &&
                (u.endMs ?? 1 << 40) >= e.startMs - 3000,
          )
          .map(
            (u) =>
                '${u.text.length > 14 ? 'msg' : u.text}@${u.requestedMs - e.startMs}..${(u.endMs ?? -1) - e.startMs}',
          );
      final mic = slowMicAt.where((t) => t <= e.endMs && t + 3000 >= e.startMs);
      slowCases.add(
        'MISSED ${e.key} p${e.priority} ${e.endMs - e.startMs}ms: ${busy.join(' | ')}'
        '${mic.isEmpty ? '' : ' | slow_mic@${mic.first - e.startMs}'}',
      );
    }
  }

  // Message coverage: every character spoken, across resumes, without a gap.
  var full = 0, cut = 0, superseded = 0, neverStarted = 0;
  Message? ownerOf(Utterance u) {
    // Only messages still alive when the utterance was requested. A full
    // text belongs to its own message; a suffix is a resumed remainder,
    // which belongs to the oldest alive message ending with it.
    final alive = messages.where(
      (m) =>
          m.requestedMs <= u.requestedMs &&
          u.requestedMs <= (m.doneMs ?? 1 << 40) &&
          m.text.endsWith(u.text),
    );
    for (final m in alive) {
      if (m.text == u.text) return m;
    }
    return alive.isEmpty ? null : alive.first;
  }

  final owners = {for (final u in tts.utterances) u: ownerOf(u)};
  for (final m in messages) {
    final parts = tts.utterances
        .where((u) => u.startMs != null && identical(owners[u], m))
        .toList();
    if (parts.isEmpty) {
      neverStarted++;
      continue;
    }
    var covered = 0;
    for (final u in parts) {
      final offset = m.text.length - u.text.length;
      if (offset > covered) break;
      covered = math.max(
        covered,
        offset + (u.ok ? u.text.length : u.reached.floor()),
      );
    }
    final newer = messages.any(
      (o) =>
          o.requestedMs > m.requestedMs &&
          o.requestedMs <= (m.doneMs ?? 1 << 40),
    );
    if (covered >= m.text.length) {
      full++;
    } else if (newer) {
      superseded++; // a newer reply replaced the queued remainder (latest wins)
    } else {
      cut++;
      final around = tts.utterances
          .where(
            (u) =>
                u.requestedMs >= m.requestedMs - 500 &&
                u.requestedMs <= (m.doneMs ?? m.requestedMs + 30000) + 500,
          )
          .map(
            (u) =>
                '${identical(owners[u], m)
                    ? 'SELF'
                    : u.text.length > 14
                    ? 'msg'
                    : u.text}'
                '[${u.requestedMs - m.requestedMs}/${(u.startMs ?? -1) - m.requestedMs}/${(u.endMs ?? -1) - m.requestedMs}'
                '${u.ok ? '' : ' r=${u.reached.floor()}'}${u.fault ? ' F' : ''}]',
          );
      cutCases.add(
        'done=${(m.doneMs ?? -1) - m.requestedMs} ${around.join(' ')}',
      );
      cutCases.add(
        'covered=$covered/${m.text.length} parts=${parts.length} newer=$newer '
        'last_ok=${parts.last.ok} last_fault=${parts.last.fault}',
      );
    }
  }
  final vlm = messages.where((m) => m.vlm).length;
  await dispose();
  await tester.pump(const Duration(seconds: 5));
  return {
    'implementation': legacy
        ? 'before (frozen copy)'
        : 'after (SafetyTtsService)',
    'simulated_minutes': minutes,
    'frames': frames,
    'utterances': tts.utterances.length,
    'overlapping_native_speech': tts.overlaps,
    'injected_engine_errors': tts.errors,
    'injected_hung_utterances': tts.hangs,
    'slow_microphone_releases': slowMic,
    'microphone_acquisitions': micDelays,
    'critical_episodes_ge_1s': critical,
    'critical_spoken': latencies.length,
    'critical_cooldown_suppressed': cooldown,
    'critical_missed_without_fault': missed,
    'critical_missed_near_injected_fault': missedFault,
    'critical_latency_ms': {
      'p50': pct(latencies, .5),
      'p95': pct(latencies, .95),
      'max': latencies.isEmpty ? null : latencies.reduce(math.max),
    },
    'messages': messages.length,
    'vlm_messages': vlm,
    'messages_spoken_completely': full,
    'messages_cut_off': cut,
    'messages_superseded_by_newer_reply': superseded,
    'messages_never_started_superseded_or_expired': neverStarted,
    'message_futures_pending_after_drain': pendingMessages,
    'max_internal_sizes': maxSizes,
    'debug_slow_critical': slowCases,
    'debug_cut_messages': cutCases,
  };
}

void main() {
  final results = <Map<String, Object?>>[];
  for (final minutes in [10, 30]) {
    testWidgets('soak $minutes min: before vs after', (tester) async {
      final before = await soak(tester, legacy: true, minutes: minutes);
      final after = await soak(tester, legacy: false, minutes: minutes);
      results.addAll([before, after]);
      expect(after['overlapping_native_speech'], 0);
      expect(after['message_futures_pending_after_drain'], 0);
      expect(after['critical_missed_without_fault'], 0);
      expect(after['messages_cut_off'], 0);
      final sizes = after['max_internal_sizes']! as Map<String, int>;
      expect(sizes['pending_messages'], lessThanOrEqualTo(1));
      for (final key in [
        'visible_alerts',
        'enqueued',
        'last_spoken',
        'confirmed_at',
      ]) {
        // 5 classes x 3 sides, centre also as P0: at most 20 identities.
        expect(sizes[key], lessThanOrEqualTo(20), reason: key);
      }
    }, timeout: const Timeout(Duration(minutes: 30)));
  }
  tearDownAll(() {
    File('tool/bench/results/speech_soak.json')
      ..createSync(recursive: true)
      ..writeAsStringSync(
        '${const JsonEncoder.withIndent(' ').convert(results)}\n',
      );
  });
}
