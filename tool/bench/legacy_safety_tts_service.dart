// FROZEN COPY of lib/services/safety_tts_service.dart BEFORE the Speech
// Manager fixes (fixed 30 s / 8 s timeout, replies dropped when a warning
// interrupts them, onError not releasing the job, microphone released and
// re-acquired between queued utterances). Recovered verbatim; only renamed.
// Used solely by test/speech_soak_test.dart for the before/after soak.
// ignore_for_file: prefer_final_fields
import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter_tts/flutter_tts.dart';

import 'package:navisense/services/safety_service.dart';
import 'package:navisense/services/safety_diagnostics.dart';

enum LegacyTtsState { idle, speaking, interrupting, error }

class _LegacySpeech {
  _LegacySpeech(
    this.text,
    this.createdAt, {
    this.alert,
    this.remember = true,
    this.owner,
    this.isCurrent,
    this.enqueuedUs = 0,
    String? messageId,
  }) : id = messageId ?? 'speech:${++_sequence}';
  static int _sequence = 0;
  final int enqueuedUs;
  int? startedUs;
  String cancelReason = 'EXPLICIT_CANCEL';
  final Object? owner;
  final bool Function()? isCurrent;
  final bool remember;
  String text;
  final DateTime createdAt;
  SafetyAlert? alert;
  final done = Completer<void>();
  final cancelled = Completer<void>();
  int get priority => alert?.priority ?? 1;
  final String id;
  void finish() {
    if (!done.isCompleted) done.complete();
  }

  void cancel([String reason = 'EXPLICIT_CANCEL']) {
    cancelReason = reason;
    if (!cancelled.isCompleted) cancelled.complete();
  }
}

/// One engine and one serialized speaker for warnings and voice/VLM replies.
/// Queue bounds: one active utterance, latest scene alerts, one manual reply.
class LegacySafetyTtsService {
  factory LegacySafetyTtsService({
    FlutterTts? tts,
    DateTime Function()? clock,
    SafetyDiagnostics? diagnostics,
  }) {
    final timeline = diagnostics ?? SafetyDiagnostics();
    return LegacySafetyTtsService._(
      tts ?? FlutterTts(),
      clock ?? timeline.now,
      timeline,
    );
  }
  LegacySafetyTtsService._(this._tts, this._clock, this.diagnostics)
    : _safety = SafetyService(clock: _clock, diagnostics: diagnostics);
  final SafetyDiagnostics diagnostics;
  LegacyTtsState state = LegacyTtsState.idle;
  final Map<String, int> _enqueuedUs = {};
  final Map<String, String> _messageIds = {}, _queueSignatures = {};
  Timer? _recovery;
  int _recoveryAttempts = 0;
  void _event(
    String event,
    _LegacySpeech job,
    String reason, [
    Map<String, Object?> metrics = const {},
  ]) => diagnostics.emit(
    event,
    reason: reason,
    data: {
      'message_id': job.id,
      'warning_key': ?job.alert?.key,
      'track_keys': ?job.alert?.identities,
      'priority': WarningPriority.label(job.priority),
      ...metrics,
    },
  );
  void _suppressed(SafetyAlert alert, String reason) => diagnostics.emit(
    'WARNING_SUPPRESSED',
    reason: reason,
    data: {
      'message_id': alert.key,
      'priority': WarningPriority.label(alert.priority),
    },
  );

  final FlutterTts _tts;
  final DateTime Function() _clock;
  final SafetyService _safety;
  final Map<String, DateTime> _lastSpoken = {};
  List<SafetyAlert> _visible = const [];
  Future<void>? _initialization, _runner, _stopping;
  _LegacySpeech? _active, _message;
  Timer? _expiry;
  DateTime? _retryAfter;
  bool _enabled = true, _disposed = false, _audioBlocked = false;
  int _frames = 0;
  Future<void> Function(bool speaking)? onSpeakingChanged;
  bool Function(int priority)? deferAlert;
  double? lastResponseMs, lastObstacleToSpeechMs;
  void Function(double responseMs, double? obstacleMs)? onSpeechStarted;
  void Function(Map<String, double> metrics)? onLatencyMeasured;
  void Function(Object? owner, Map<String, double> metrics)? onMessageStarted;
  DateTime? _speakRequestedAt;
  int? _speakRequestedUs;
  final Map<String, DateTime> _confirmedAt = {};
  final Map<String, DateTime> _failedUntil = {};

  static const alertMaxAge = Duration(milliseconds: 1500);
  static const messageMaxAge = Duration(seconds: 4);
  String describeScene() => _safety.describeScene();

  bool get enabled => _enabled;
  bool get isSpeaking => _active != null;
  bool get isWarning => _active?.alert != null;
  String get currentText => _active?.text ?? '';
  String lastSpokenText = '';
  bool offlineVoiceReady = false;
  String? lastError;
  double lastSafetyMs = 0;

  Future<void> initialize() {
    if (_disposed) return Future.error(StateError('TTS disposed'));
    return _initialization ??= _setup().onError((
      Object error,
      StackTrace stack,
    ) {
      _initialization = null;
      offlineVoiceReady = false;
      lastError = error.toString();
      _retryAfter = _clock().add(const Duration(seconds: 10));
      Error.throwWithStackTrace(error, stack);
    });
  }

  Future<void> _setup() async {
    _tts.setErrorHandler((message) {
      lastError = message;
      offlineVoiceReady = false;
      state = LegacyTtsState.error;
      final active = _active;
      if (active != null) _event('TTS_ERROR', active, 'ENGINE_ERROR');
      debugPrint('TTS ENGINE ERROR: $message');
    });
    _tts.setStartHandler(() {
      final active = _active;
      if (active == null ||
          active.cancelled.isCompleted ||
          _speakRequestedUs == null) {
        return;
      }
      final now = _clock();
      active.startedUs ??= diagnostics.nowUs;
      state = LegacyTtsState.speaking;
      _event('TTS_STARTED', active, 'NATIVE_START', {
        'enqueue_to_start_ms': (diagnostics.nowUs - active.enqueuedUs) / 1000,
      });
      final repeat = _lastSpoken.containsKey(active.alert?.cooldownKey);
      // Only native-started speech is eligible for the repeat command.
      if (active.remember) lastSpokenText = active.text;
      final requested = _speakRequestedAt;
      if (requested != null) {
        lastResponseMs = (diagnostics.nowUs - _speakRequestedUs!) / 1000;
      }
      lastObstacleToSpeechMs = null;
      final key = active.alert?.key;
      if (key != null) {
        for (final identity in active.alert!.cooldownKeys) {
          _lastSpoken[identity] = now;
        }
        final confirmed = _confirmedAt[key];
        if (confirmed != null) {
          lastObstacleToSpeechMs =
              now.difference(confirmed).inMicroseconds / 1000;
        }
      }
      final alert = active.alert;
      if (alert == null) {
        onMessageStarted?.call(active.owner, {
          'tts_queue_ms':
              now.difference(active.createdAt).inMicroseconds / 1000,
          'tts_native_start_ms': ?lastResponseMs,
        });
      }
      if (alert != null &&
          alert.confirmedAt != null &&
          alert.firstResultAt != null &&
          alert.firstCameraAt != null) {
        // Engine start callback, not an acoustic measurement or physical onset.
        diagnostics.trace(
          'SAFETY LATENCY key=${alert.key} repeat=$repeat '
          'result_to_confirmation_ms=${alert.confirmedAt!.difference(alert.firstResultAt!).inMicroseconds / 1000} '
          'confirmation_to_tts_ms=${now.difference(alert.confirmedAt!).inMicroseconds / 1000} '
          'camera_to_tts_ms=${now.difference(alert.firstCameraAt!).inMicroseconds / 1000} '
          'evidence_age_at_tts_ms=${now.difference(alert.observedAt).inMicroseconds / 1000}',
        );
        // Collect first announcements separately from cooldown repeats.
        if (!repeat) {
          onLatencyMeasured?.call({
            'camera_to_yolo_ms':
                alert.firstResultAt!
                    .difference(alert.firstCameraAt!)
                    .inMicroseconds /
                1000,
            'yolo_to_confirmation_ms':
                alert.confirmedAt!
                    .difference(alert.firstResultAt!)
                    .inMicroseconds /
                1000,
            'confirmation_to_tts_ms':
                now.difference(alert.confirmedAt!).inMicroseconds / 1000,
            'camera_to_tts_ms':
                now.difference(alert.firstCameraAt!).inMicroseconds / 1000,
          });
        }
      }
      if (lastResponseMs != null) {
        onSpeechStarted?.call(lastResponseMs!, lastObstacleToSpeechMs);
      }
    });
    final language = await _tts.setLanguage('ru-RU');
    if (language is num && language < 0) {
      throw StateError('Russian TTS language data unavailable');
    }
    if (defaultTargetPlatform == TargetPlatform.android) {
      final voices = await _tts.getVoices;
      Map<String, String>? selected;
      if (voices is List) {
        for (final voice in voices) {
          if (voice is! Map) continue;
          final locale = voice['locale']?.toString() ?? '';
          final network = voice['network_required'];
          final features = voice['features']?.toString().toLowerCase() ?? '';
          if (locale.toLowerCase().replaceAll('_', '-').startsWith('ru-') &&
              (network == '0' || network == 0 || network == false) &&
              !features.contains('notinstalled') &&
              voice['name'] is String) {
            selected = {'name': voice['name'] as String, 'locale': locale};
            break;
          }
        }
      }
      if (selected == null) {
        throw StateError(
          'Install an offline Russian voice in Android TTS settings',
        );
      }
      final result = await _tts.setVoice(selected);
      if (result != 1) {
        throw StateError('Cannot select offline Russian TTS voice');
      }
      await _tts.setQueueMode(0);
      await _tts.setAudioAttributesForNavigation();
      diagnostics.trace(
        'TTS OFFLINE voice=${selected['name']} network_required=false',
      );
    }
    await _tts.setSpeechRate(0.50);
    await _tts.setPitch(1.0);
    await _tts.setVolume(1.0);
    await _tts.awaitSpeakCompletion(true);
    offlineVoiceReady = true;
    lastError = null;
    _retryAfter = null;
    diagnostics.trace('Safety TTS initialized: single speaker');
  }

  /// Called once per accepted result. No TTS future is awaited by the camera.
  List<SafetyAlert> onDetections({
    required Iterable<dynamic> detections,
    required int imageWidth,
    required int imageHeight,
    bool allowReliableDepth = false,
    double frameAgeMs = 0,
  }) {
    final watch = Stopwatch()..start();
    final alerts = _safety.evaluate(
      detections: detections,
      imageWidth: imageWidth,
      imageHeight: imageHeight,
      allowReliableDepth: allowReliableDepth,
      frameAgeMs: frameAgeMs,
    );
    onFrame(alerts);
    lastSafetyMs = watch.elapsedMicroseconds / 1000;
    if (diagnostics.verbose && (++_frames <= 3 || _frames % 30 == 0)) {
      diagnostics.trace(
        'SAFETY PERF safety_ms=${lastSafetyMs.toStringAsFixed(3)} '
        'confirmed=${alerts.length} speaking=$isSpeaking',
      );
    }
    return alerts;
  }

  /// Input must be temporally confirmed observations, not raw server text.
  void onFrame(List<SafetyAlert> alerts) {
    if (_disposed || !_enabled) return;
    final now = _clock();
    _visible =
        alerts
            .where(
              (a) =>
                  a.priority >= 1 &&
                  a.priority <= 4 &&
                  a.key.isNotEmpty &&
                  a.text.isNotEmpty &&
                  _fresh(a, now),
            )
            .toList()
          ..sort((a, b) {
            final priority = b.priority.compareTo(a.priority);
            return priority != 0
                ? priority
                : b.riskScore.compareTo(a.riskScore);
          });
    for (final alert in alerts) {
      if (!_fresh(alert, now)) _suppressed(alert, 'STALE_FRAME');
    }
    final queuedKeys = _visible.map((a) => a.key).toSet();
    _enqueuedUs.removeWhere((key, _) => !queuedKeys.contains(key));
    _messageIds.removeWhere((key, _) => !queuedKeys.contains(key));
    _queueSignatures.removeWhere((key, _) => !queuedKeys.contains(key));
    for (final alert in _visible) {
      final active = _active?.alert;
      if (active?.key == alert.key &&
          active?.priority == alert.priority &&
          listEquals(active?.cooldownKeys, alert.cooldownKeys)) {
        continue;
      }
      if (alert.cooldownKeys.every((key) {
        final spoken = _lastSpoken[key];
        return spoken != null &&
            now.difference(spoken) < cooldownFor(alert.priority);
      })) {
        _suppressed(alert, 'COOLDOWN');
        continue;
      }
      final signature = '${alert.priority}:${alert.cooldownKeys.join(',')}';
      if (_queueSignatures[alert.key] != signature) {
        _enqueuedUs.remove(alert.key);
        _queueSignatures[alert.key] = signature;
      }
      _enqueuedUs.putIfAbsent(alert.key, () {
        final at = diagnostics.nowUs;
        final job = _LegacySpeech(
          alert.text,
          now,
          alert: alert,
          enqueuedUs: at,
        );
        _messageIds[alert.key] = job.id;
        _event('TTS_ENQUEUED', job, 'FRESH_CONFIRMED_WARNING', {
          if (alert.decisionAtUs != null)
            'decision_to_enqueue_ms': (at - alert.decisionAtUs!) / 1000,
        });
        _event('WARNING_ENQUEUED', job, 'FRESH_CONFIRMED_WARNING');
        return at;
      });
    }
    _lastSpoken.removeWhere(
      (_, time) => now.difference(time) > const Duration(minutes: 5),
    );
    final keys = _visible.map((a) => a.key).toSet();
    _confirmedAt.removeWhere((key, _) => !keys.contains(key));
    for (final key in keys) {
      _confirmedAt.putIfAbsent(key, () => now);
    }
    _failedUntil.removeWhere((_, until) => !now.isBefore(until));
    final active = _active;
    final candidate = _pickAlert();
    // Evidence freshness applies before native submission. Once started, a
    // short warning finishes unless a higher priority or explicit stop wins.
    if (active != null &&
        candidate != null &&
        candidate.priority >= 3 &&
        candidate.priority > active.priority) {
      active.cancel('HIGHER_PRIORITY');
    }
    _scheduleExpiry();
    _kick();
  }

  bool _fresh(SafetyAlert alert, DateTime now) {
    final age = now.difference(alert.observedAt);
    return !age.isNegative && age < alertMaxAge;
  }

  static Duration cooldownFor(int priority) => Duration(
    seconds: priority >= 3
        ? 12
        : priority == 2
        ? 20
        : 30,
  );

  SafetyAlert? _pickAlert() {
    final now = _clock();
    SafetyAlert? best;
    for (final alert in _visible) {
      if (deferAlert?.call(alert.priority) == true && alert.priority < 3) {
        _suppressed(alert, 'LOWER_PRIORITY');
        continue;
      }
      final coolingDown = alert.cooldownKeys.every((key) {
        final spoken = _lastSpoken[key];
        return spoken != null &&
            now.difference(spoken) < cooldownFor(alert.priority);
      });
      if (!_fresh(alert, now) ||
          _active?.alert?.key == alert.key ||
          alert.cooldownKeys.every(
            (identity) => _failedUntil[identity]?.isAfter(now) ?? false,
          ) ||
          coolingDown) {
        _suppressed(
          alert,
          !_fresh(alert, now)
              ? 'STALE_FRAME'
              : _active?.alert?.key == alert.key
              ? 'DUPLICATE'
              : coolingDown
              ? 'COOLDOWN'
              : 'QUEUE_POLICY',
        );
        continue;
      }
      if (best == null || alert.priority > best.priority) {
        best = alert;
      } else if (alert.priority == best.priority) {
        final queued = (_enqueuedUs[alert.key] ?? diagnostics.nowUs).compareTo(
          _enqueuedUs[best.key] ?? diagnostics.nowUs,
        );
        if (queued < 0 ||
            (queued == 0 &&
                (alert.riskScore > best.riskScore ||
                    (alert.riskScore == best.riskScore &&
                        alert.confidence > best.confidence)))) {
          best = alert;
        }
      }
    }
    return best;
  }

  void _scheduleExpiry() {
    _expiry?.cancel();
    _expiry = null;
    if (_disposed) return;
    final deadlines = [
      for (final alert in _visible) alert.observedAt.add(alertMaxAge),
      if (_message != null) _message!.createdAt.add(messageMaxAge),
    ];
    if (deadlines.isEmpty) return;
    deadlines.sort();
    final delay = deadlines.first.difference(_clock());
    _expiry = Timer(delay.isNegative ? Duration.zero : delay, () {
      final now = _clock();
      _visible = _visible.where((a) {
        if (_fresh(a, now)) return true;
        _suppressed(a, 'STALE_FRAME');
        return false;
      }).toList();
      final message = _message;
      if (message != null &&
          now.difference(message.createdAt) >= messageMaxAge) {
        _event('TTS_DROPPED', message, 'STALE_MESSAGE');
        message.finish();
        _message = null;
      }
      _scheduleExpiry();
      _kick();
    });
  }

  void _kick() {
    if (_disposed ||
        _audioBlocked ||
        _runner != null ||
        (_retryAfter != null && _clock().isBefore(_retryAfter!))) {
      return;
    }
    if ((_message == null) && (!_enabled || _pickAlert() == null)) return;
    _runner = _run().whenComplete(() {
      _runner = null;
      _kick();
    });
  }

  Future<void> _run() async {
    try {
      await initialize();
      await _stopping;
      while (!_disposed && !_audioBlocked) {
        // Re-read the latest scene after initialization/stop, never an old job.
        final alert = _enabled ? _pickAlert() : null;
        final pendingMessage = _message;
        _LegacySpeech? job;
        if (alert != null && (alert.priority >= 3 || pendingMessage == null)) {
          job = _LegacySpeech(
            alert.text,
            _clock(),
            alert: alert,
            enqueuedUs: _enqueuedUs[alert.key] ?? diagnostics.nowUs,
            messageId: _messageIds[alert.key],
          );
        } else if (pendingMessage != null) {
          _message = null;
          if (_clock().difference(pendingMessage.createdAt) >= messageMaxAge ||
              pendingMessage.isCurrent?.call() == false) {
            _event('TTS_DROPPED', pendingMessage, 'STALE_OR_CANCELLED_MESSAGE');
            pendingMessage.finish();
            continue;
          }
          job = pendingMessage;
        }
        if (job == null) break;
        _active = job;
        _scheduleExpiry();

        diagnostics.trace(
          'TTS ${job.alert == null ? 'COMMAND' : 'WARNING'} '
          'priority=${job.priority}',
        );
        final watch = Stopwatch()..start();
        try {
          // Our cancellation also covers engines whose speak future never
          // resolves after stop. Native stop still precedes the next speak.
          await onSpeakingChanged?.call(true);
          if (_disposed ||
              job.cancelled.isCompleted ||
              job.isCurrent?.call() == false ||
              (job.alert != null &&
                  (!_fresh(job.alert!, _clock()) ||
                      !_visible.any((a) => a.key == job!.alert!.key)))) {
            _event('TTS_DROPPED', job, 'STALE_OR_CANCELLED_BEFORE_START');
            continue;
          }
          _speakRequestedAt = _clock();
          _speakRequestedUs = diagnostics.nowUs;
          final distanceExpiry = job.alert?.distanceValidUntil;
          if (distanceExpiry != null &&
              !distanceExpiry.isAfter(
                _clock().add(const Duration(milliseconds: 250)),
              )) {
            job.text = job.alert!.qualitativeText ?? job.text;
            final old = job.alert!;
            if (old.priority == WarningPriority.p0.value) {
              job.alert = SafetyAlert(
                key: old.key,
                text: job.text,
                priority: WarningPriority.p1.value,
                observedAt: old.observedAt,
                confidence: old.confidence,
                identities: old.identities
                    .map((key) => key.replaceFirst(RegExp(r':4$'), ':3'))
                    .toList(),
                firstResultAt: old.firstResultAt,
                firstCameraAt: old.firstCameraAt,
                confirmedAt: old.confirmedAt,
                detectedAtUs: old.detectedAtUs,
                decisionAtUs: old.decisionAtUs,
              );
              _event(
                'RISK_EVALUATED',
                job,
                'METRIC_DEPTH_EXPIRED_DOWNGRADED_TO_P1',
              );
            }
          }
          final result = await Future.any<dynamic>([
            _tts.speak(job.text),
            job.cancelled.future.then((_) => 0),
          ]).timeout(Duration(seconds: job.alert == null ? 30 : 8));
          if (job.cancelled.isCompleted) {
            state = LegacyTtsState.interrupting;
            _event('TTS_INTERRUPTED', job, job.cancelReason);
            if (job.cancelReason == 'HIGHER_PRIORITY' && job.alert != null) {
              for (final key in job.alert!.cooldownKeys) {
                _lastSpoken.remove(key);
              }
            }
            await _stopNative();
          } else if (result == 1) {
            offlineVoiceReady = true;
            lastError = null;
            if (job.alert != null) {
              for (final identity in job.alert!.cooldownKeys) {
                _lastSpoken[identity] = _clock();
              }
            }
            _event('TTS_COMPLETED', job, 'NATIVE_COMPLETION', {
              if (job.startedUs != null)
                'start_to_completion_ms':
                    (diagnostics.nowUs - job.startedUs!) / 1000,
            });
            if (job.alert != null) {
              _event('WARNING_SPOKEN', job, 'NATIVE_COMPLETION');
            }
          } else {
            state = LegacyTtsState.error;
            _event('TTS_ERROR', job, 'INCOMPLETE_SPEECH');
            offlineVoiceReady = false;
            lastError = 'TTS did not complete speech';
            if (job.alert != null) {
              for (final identity in job.alert!.cooldownKeys) {
                _lastSpoken.remove(identity);
              }
              for (final identity in job.alert!.cooldownKeys) {
                _failedUntil[identity] = _clock().add(
                  const Duration(seconds: 2),
                );
              }
            }
            await _stopNative();
          }
        } catch (error) {
          state = LegacyTtsState.error;
          _event(
            'TTS_ERROR',
            job,
            error is TimeoutException ? 'COMPLETION_TIMEOUT' : 'SPEECH_FAILED',
          );
          lastError = error.toString();
          offlineVoiceReady = false;
          debugPrint('TTS speech failed: $error');
          if (job.alert != null) {
            for (final identity in job.alert!.cooldownKeys) {
              _lastSpoken.remove(identity);
            }
            for (final identity in job.alert!.cooldownKeys) {
              _failedUntil[identity] = _clock().add(const Duration(seconds: 2));
            }
          }
          await _stopNative();
        } finally {
          diagnostics.trace(
            'TTS PERF priority=${job.priority} '
            'speech_ms=${watch.elapsedMilliseconds} cancelled=${job.cancelled.isCompleted}',
          );
          job.finish();
          if (job.alert != null && _messageIds[job.alert!.key] == job.id) {
            _enqueuedUs.remove(job.alert!.key);
            _messageIds.remove(job.alert!.key);
          }
          _active = null;
          _speakRequestedAt = null;
          _speakRequestedUs = null;
          if (offlineVoiceReady && !_audioBlocked) state = LegacyTtsState.idle;
          if (!_audioBlocked) await onSpeakingChanged?.call(false);
          _scheduleExpiry();
        }
      }
    } catch (error) {
      state = LegacyTtsState.error;
      diagnostics.emit(
        'TTS_ERROR',
        reason: 'INITIALIZATION_OR_AUDIO_HANDOFF_FAILED',
        data: {
          'message_id': _message?.id,
          'priority': WarningPriority.label(_message?.priority ?? 1),
        },
      );
      debugPrint('TTS unavailable: $error');
      _message?.finish();
      _message = null;
    }
  }

  /// Latest reply replaces any queued reply. Important warnings may interrupt.
  Future<void> speakMessage(
    String text, {
    bool remember = true,
    Object? owner,
    bool Function()? isCurrent,
  }) {
    if (_disposed || _audioBlocked || text.trim().isEmpty) {
      return Future.value();
    }
    if (_message != null) {
      _event('TTS_DROPPED', _message!, 'QUEUE_POLICY_LATEST_REPLY');
    }
    _message?.finish();
    final job = _LegacySpeech(
      text,
      _clock(),
      remember: remember,
      owner: owner,
      isCurrent: isCurrent,
      enqueuedUs: diagnostics.nowUs,
    );
    _event('TTS_ENQUEUED', job, 'MANUAL_REPLY');
    _message = job;
    _scheduleExpiry();
    _kick();
    return job.done.future;
  }

  /// Cancel one manual producer without stopping an automatic safety warning.
  void cancelMessage(Object owner) {
    if (identical(_message?.owner, owner)) {
      if (_message != null) _event('TTS_DROPPED', _message!, 'OWNER_CANCELLED');
      _message?.finish();
      _message = null;
    }
    if (_active?.alert == null && identical(_active?.owner, owner)) {
      _active?.cancel();
    }
    _scheduleExpiry();
    _kick();
  }

  void setEnabled(bool value) {
    if (_disposed || _enabled == value) return;
    _enabled = value;
    _visible = const [];
    _enqueuedUs.clear();
    _messageIds.clear();
    _queueSignatures.clear();
    _safety.reset();
    _confirmedAt.clear();
    if (!value && _active?.alert != null) _active!.cancel();
    _scheduleExpiry();
    _kick();
  }

  /// Mode transitions clear evidence but retain the engine and cooldown.
  /// Manual replies survive an automatic mode change.
  void resetScene() {
    _visible = const [];
    _enqueuedUs.clear();
    _messageIds.clear();
    _queueSignatures.clear();
    _safety.reset();
    _confirmedAt.clear();
    if (_active?.alert != null) _active!.cancel();
    _scheduleExpiry();
  }

  Future<void> _stopNative() {
    return _stopping ??= Future.sync(() => _tts.stop())
        .timeout(const Duration(seconds: 2))
        .then<void>(
          (result) {
            if (result == 1) {
              _audioBlocked = false;
              _recovery?.cancel();
              _recovery = null;
              _recoveryAttempts = 0;
            } else {
              _audioBlocked = true;
              offlineVoiceReady = false;
              lastError = 'TTS could not confirm stop';
              if (_active != null) {
                _event('TTS_ERROR', _active!, 'STOP_NOT_CONFIRMED');
              }
              _message?.finish();
              _message = null;
            }
          },
          onError: (Object error, StackTrace stack) {
            // Never start another utterance if native stop cannot be confirmed.
            _audioBlocked = true;
            offlineVoiceReady = false;
            lastError = 'TTS stop failed: $error';
            if (_active != null) _event('TTS_ERROR', _active!, 'STOP_FAILED');
            _message?.finish();
            _message = null;
            debugPrint(lastError);
          },
        )
        .whenComplete(() {
          _stopping = null;
          if (_audioBlocked && !_disposed && _recoveryAttempts < 3) {
            state = LegacyTtsState.error;
            _recovery?.cancel();
            _recovery = Timer(const Duration(seconds: 2), () {
              _recoveryAttempts++;
              unawaited(recoverAudio());
            });
          }
        });
  }

  /// Recovery must confirm native silence before another utterance can start.
  Future<void> recoverAudio() async {
    if (_disposed) return;
    _recovery?.cancel();
    _recovery = null;
    await _stopNative();
    if (!_audioBlocked) {
      offlineVoiceReady = true;
      lastError = null;
      state = LegacyTtsState.idle;
      await onSpeakingChanged?.call(false);
      _kick();
    }
  }

  Future<void> stop() {
    resetScene();
    _message?.finish();
    _message = null;
    _active?.cancel();
    _expiry?.cancel();
    _expiry = null;
    // No native speech has been submitted while initialization is pending.
    // Calling stop then can hang on Android's not-yet-connected TTS engine.
    if (_active == null) return _stopping ?? Future.value();
    return _stopNative();
  }

  Future<void> dispose() async {
    if (_disposed) return;
    _disposed = true;
    _recovery?.cancel();
    _enabled = false;
    await stop();
    await _runner;
  }
}
