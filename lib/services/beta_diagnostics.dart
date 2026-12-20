import 'dart:convert';
import 'dart:math' as math;

import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';

import 'field_event_log.dart';
import 'voice_command_parser.dart';

class BetaPlatform {
  static const channel = MethodChannel('navigation/beta');
  Future<Map<String, dynamic>> metadata() async =>
      Map<String, dynamic>.from(await channel.invokeMethod('metadata') as Map);

  /// Android's own record of the last crash, see LastCrash.kt.
  Future<Map<String, dynamic>> lastCrash() async => Map<String, dynamic>.from(
    await channel.invokeMethod('lastCrash') as Map? ?? const {},
  );
  Future<void> acceptWelcome() => channel.invokeMethod('acceptWelcome');
  Future<void> share(String json) =>
      channel.invokeMethod('shareReport', {'json': json});
}

/// Why the app last closed by itself. [kind] is null when Android has no such
/// record.
class LastCrash {
  const LastCrash({
    this.kind,
    this.time,
    this.thread,
    this.message,
    this.libraries = const [],
  });

  /// Null when the phone cannot tell (Android 10 and older).
  static LastCrash? parse(Map<String, dynamic> native) {
    if (native['supported'] != true) return null;
    final kind = native['kind'];
    if (!_kinds.containsKey(kind)) return const LastCrash();
    String? text(Object? value) => value is String && value.trim().isNotEmpty
        ? value.trim().substring(0, math.min(160, value.trim().length))
        : null;
    return LastCrash(
      kind: kind as String,
      time: native['time_ms'] is int
          ? DateTime.fromMillisecondsSinceEpoch(native['time_ms'] as int)
          : null,
      thread: text(native['thread']),
      message: text(native['message']),
      libraries: [
        for (final name in native['libraries'] as List? ?? const [])
          if (name is String && RegExp(r'^[\w.+@-]{1,64}$').hasMatch(name))
            name,
      ],
    );
  }

  static const _kinds = {
    'java': 'ошибка в программе',
    'native': 'ошибка в библиотеке',
    'anr': 'приложение зависло',
    'low_memory': 'не хватило памяти телефона',
  };

  final String? kind, thread, message;
  final DateTime? time;
  final List<String> libraries;

  String get description {
    if (kind == null) return 'не было';
    String two(int n) => '$n'.padLeft(2, '0');
    final at = time;
    return [
      if (at != null)
        '${two(at.day)}.${two(at.month)}.${at.year} '
            '${two(at.hour)}:${two(at.minute)}',
      _kinds[kind]!,
      if (thread != null) 'поток $thread',
      if (libraries.isNotEmpty) libraries.join(', '),
      ?message,
    ].join('; ');
  }

  Map<String, Object?> toJson() => {
    'kind': kind ?? 'none',
    if (time != null) 'time': time!.toUtc().toIso8601String(),
    'thread': ?thread,
    'message': ?message,
    if (libraries.isNotEmpty) 'libraries': libraries,
  };
}

/// An allowlisted, bounded, memory-only report. No transcripts or raw
/// exceptions, except the system's message about a library crash.
class BetaDiagnostics extends ChangeNotifier {
  final Stopwatch _clock = Stopwatch()..start();
  final Map<String, String> _statuses = {};
  final Map<String, int> _counters = {};
  final Map<String, List<double>> _metrics = {};
  final List<Map<String, dynamic>> _errors = [];
  final List<Map<String, dynamic>> _trials = [];

  /// Route events for field metrics (missed obstacles, false alarms...).
  final FieldEventLog field = FieldEventLog();
  Map<String, String> get statuses => Map.unmodifiable(_statuses);
  Map<String, int> get counters => Map.unmodifiable(_counters);
  List<Map<String, dynamic>> get trials => List.unmodifiable(_trials);
  Map<String, dynamic> _device = {};
  Map<String, dynamic> _app = {};
  LastCrash? _lastCrash;

  /// Null until it is read, or when the phone cannot tell.
  LastCrash? get lastCrash => _lastCrash;
  set lastCrash(LastCrash? value) {
    _lastCrash = value;
    notifyListeners();
  }

  /// AdaptiveYoloService.summary: which engine runs the detector, and the
  /// measured times. Empty until the phone's GPU has been looked at.
  String get detectorEngine => _detectorEngine;
  String _detectorEngine = '';
  set detectorEngine(String value) {
    if (value == _detectorEngine) return;
    _detectorEngine = value;
    notifyListeners();
  }

  VoiceCommand lastCommand = VoiceCommand.unknown;
  Map<String, dynamic>? _trial;
  int? _commandAt;
  bool get trialActive => _trial != null;

  static const _components = {'oww', 'vosk', 'yolo', 'tts', 'mode'};
  static const _states = {
    'uninitialized',
    'loading',
    'ready',
    'listening',
    'processing',
    'speaking',
    'idle',
    'handoff',
    'cancelled',
    'error',
    'disposed',
    'commandExecution',
    'loadingModel',
    'offline',
    'connected',
    'stopped',
    'unavailable',
  };
  static const _metricNames = {
    'oww_inference_ms',
    'oww_score_peak',
    'microphone_rms',
    'vosk_load_ms',
    'vosk_audio_ms',
    'vosk_after_speech_ms',
    'vosk_compute_ms',
    'tts_native_start_ms',
    // Before each phrase: waiting for the wake recorder to close (release)
    // or only muting it (mute); see WakeWordService.muteForSpeech.
    'microphone_release_ms',
    'microphone_mute_ms',
    'confirmation_to_tts_ms',
    'camera_to_tts_ms',
    'camera_to_yolo_ms',
    'yolo_inference_ms',
    'yolo_to_confirmation_ms',
    'command_to_tts_ms',
    'battery_percent',
    'battery_drain_pct_per_hour',
    'thermal_status',
    'battery_celsius',
    'frame_interval_ms',
  };
  static const _errorCodes = {
    'init_failed',
    'audio_failed',
    'recognition_failed',
    'timeout',
    'share_failed',
    'no_command',
    'inference_failed',
  };
  static const _conditions = {
    'quiet',
    'conversation',
    'outdoor_safe',
    'near',
    'far',
    'fast',
    'slow',
    'unseen_speaker',
  };

  void configure(Map<String, dynamic> native) {
    _app = {
      if (native['version_name'] case final String version
          when RegExp(r'^[a-zA-Z0-9.+_-]{1,64}$').hasMatch(version))
        'version_name': version,
      if (native['version_code'] is int) 'version_code': native['version_code'],
      'application_id': 'kz.navisense.app',
      'oww_threshold': 0.88,
      'offline_only': const bool.fromEnvironment(
        'OFFLINE_ONLY',
        defaultValue: true,
      ),
      'oww_enabled': const bool.fromEnvironment(
        'OWW_ENABLED',
        defaultValue: true,
      ),
      'oww_actions_enabled': const bool.fromEnvironment(
        'OWW_ACTIONS_ENABLED',
        defaultValue: true,
      ),
      if (native['signing_certificate_sha256'] case final String certificate
          when RegExp(r'^[a-f0-9]{64}$').hasMatch(certificate))
        'signing_certificate_sha256': certificate,
    };
    _device = {
      if (native['android_sdk'] is int) 'android_sdk': native['android_sdk'],
      'abis': (native['abis'] as List? ?? [])
          .where(
            (v) =>
                const {'arm64-v8a', 'armeabi-v7a', 'x86', 'x86_64'}.contains(v),
          )
          .toList(),
    };
    notifyListeners();
  }

  void status(String component, String state) {
    if (!_components.contains(component) || !_states.contains(state)) return;
    if (_statuses[component] == state) return;
    _statuses[component] = state;
    notifyListeners();
  }

  void count(String name) {
    if (!const {
      'wake_activations',
      'commands_recognized',
      'commands_unknown',
      'no_command',
      'voice_errors',
      'wake_errors',
      'vosk_primary_unknown',
      'vosk_alternatives_conflict',
      'vosk_rejected_describe',
      'vosk_rejected_describe_environment',
      'camera_blind',
      'camera_blind_recovered',
      'detection_stalled',
      'detection_recovered',
      'overheating',
      'low_battery',
    }.contains(name)) {
      return;
    }
    _counters[name] = (_counters[name] ?? 0) + 1;
    notifyListeners();
  }

  void metric(String name, double? value) {
    if (!_metricNames.contains(name) ||
        value == null ||
        !value.isFinite ||
        value < 0) {
      return;
    }
    final values = _metrics.putIfAbsent(name, () => []);
    if (values.length == 120) values.removeAt(0);
    values.add(value);
    notifyListeners();
  }

  void error(String component, String code) {
    if (!_components.contains(component) || !_errorCodes.contains(code)) return;
    if (_errors.length == 30) _errors.removeAt(0);
    _errors.add({
      'component': component,
      'code': code,
      'elapsed_ms': _clock.elapsedMilliseconds,
    });
    notifyListeners();
  }

  void wakeDetected() {
    count('wake_activations');
    final trial = _trial;
    if (trial != null) {
      trial['activation_count'] = (trial['activation_count'] as int) + 1;
    }
    if (trial != null && trial['activated'] != true) {
      trial['activated'] = true;
      trial['attempt_to_activation_ms'] =
          _clock.elapsedMilliseconds - (trial['started_ms'] as int);
    }
  }

  void recognized(VoiceCommand command) {
    lastCommand = command;
    _commandAt = command == VoiceCommand.unknown
        ? null
        : _clock.elapsedMilliseconds;
    count(
      command == VoiceCommand.unknown
          ? 'commands_unknown'
          : 'commands_recognized',
    );
    _trial?['recognized_command'] = command.name;
    notifyListeners();
  }

  void speechStarted() {
    if (_commandAt != null) {
      final elapsed = (_clock.elapsedMilliseconds - _commandAt!).toDouble();
      metric('command_to_tts_ms', elapsed);
      _trial?['command_to_tts_ms'] = elapsed;
      _commandAt = null;
    }
  }

  void commandFinished() {
    _commandAt = null;
  }

  void interruptTrial(String reason) {
    if (_trial == null ||
        !const {
          'safety_warning',
          'background',
          'navigation',
        }.contains(reason)) {
      return;
    }
    _trial!['interrupted_by'] = reason;
    notifyListeners();
  }

  void beginTrial({
    required bool expectedWake,
    required VoiceCommand expectedCommand,
    required String condition,
    required String phrase,
  }) {
    if (trialActive ||
        !_conditions.contains(condition) ||
        !const {
          'hey_navi',
          'hey_nadya',
          'hey_navigator',
          'hey_nami',
          'ordinary',
        }.contains(phrase)) {
      return;
    }
    _trial = {
      'expected_wake': expectedWake,
      'expected_command': expectedCommand.name,
      'condition': condition,
      'phrase': phrase,
      'started_ms': _clock.elapsedMilliseconds,
      'activated': false,
      'activation_count': 0,
    };
    notifyListeners();
  }

  void finishTrial() {
    final trial = _trial;
    if (trial == null) return;
    final expected = trial['expected_wake'] == true;
    final activated = trial['activated'] == true;
    final interrupted = trial.containsKey('interrupted_by');
    trial['oww_result'] = !activated && interrupted
        ? 'interrupted'
        : expected
        ? (activated ? 'hit' : 'miss')
        : (activated ? 'false_activation' : 'correct_rejection');
    trial['vosk_result'] =
        !expected || !activated || trial['expected_command'] == 'unknown'
        ? 'not_applicable'
        : trial['recognized_command'] == trial['expected_command']
        ? 'correct'
        : interrupted
        ? 'interrupted'
        : 'incorrect_or_missing';
    trial.remove('started_ms');
    if (_trials.length == 100) _trials.removeAt(0);
    _trials.add(Map<String, dynamic>.unmodifiable(trial));
    _trial = null;
    notifyListeners();
  }

  Map<String, dynamic> get snapshot => {
    'schema': 1,
    'app': Map<String, dynamic>.unmodifiable({
      ..._app,
      'last_crash': ?_lastCrash?.toJson(),
    }),
    'device': Map<String, dynamic>.unmodifiable(_device),
    'statuses': Map<String, String>.of(_statuses),
    'counters': Map<String, int>.of(_counters),
    'last_command': lastCommand.name,
    if (_detectorEngine.isNotEmpty) 'detector_engine': _detectorEngine,
    'errors': _errors.map((e) => Map<String, dynamic>.unmodifiable(e)).toList(),
    'voice_trials': List.of(_trials),
    'metrics': {for (final e in _metrics.entries) e.key: _summary(e.value)},
    'field_events': field.toJson(),
    'privacy': {
      'audio': false,
      'images': false,
      'transcripts': false,
      'location': false,
      'trial_timing':
          'attempt button to detection; not annotated acoustic latency',
    },
  };
  static Map<String, dynamic> _summary(List<double> values) {
    final sorted = values.toList()..sort();
    return {
      'n': sorted.length,
      'last': values.last,
      'p50': sorted[sorted.length ~/ 2],
      'p95': sorted[((sorted.length - 1) * .95).ceil()],
    };
  }

  String exportJson() => const JsonEncoder.withIndent('  ').convert(snapshot);
}
