import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:http/http.dart' as http;
import 'package:http_parser/http_parser.dart';

import '../core/vlm_filter_rules.dart';
import 'safety_service.dart';
import 'tls_pinning.dart';
import 'vlm_answer_filter.dart';

enum VlmState { idle, capturing, processing, speaking, cancelled, error }

/// What the user asked about the frame.
enum VlmTask {
  /// «опиши окружение»: a short scene description.
  describe,

  /// «прочитай»: signs, plates and other readable text.
  read,

  /// «какой автобус»: the route number of a bus (frame cropped to the bus).
  bus;

  /// Question sent to the model with the frame (the LAN Qwen server uses it
  /// as the user message under its own scene-description system prompt).
  String get question => switch (this) {
    describe => 'Кратко опиши, что видно на снимке.',
    read =>
      'Прочитай дословно весь хорошо читаемый текст на снимке: вывески, '
          'таблички, надписи на дверях, номера. Текст приводи в кавычках на '
          'языке оригинала. Если текста нет или он нечитаем, так и скажи.',
    bus =>
      'Какой номер маршрута у автобуса на снимке и, если видно, куда он идёт? '
          'Ответь одной фразой. Если номер не виден, так и скажи, не угадывай.',
  };

  /// Spoken while the request runs.
  String get progress => switch (this) {
    describe => 'Анализирую изображение',
    read => 'Читаю текст',
    bus => 'Смотрю номер автобуса',
  };
}

/// Measures the outgoing body stream and the subsequent wait for headers.
/// Stream completion is a software boundary, not a remote TCP acknowledgement.
class _MeasuredMultipartRequest extends http.MultipartRequest
    with http.Abortable {
  _MeasuredMultipartRequest(super.method, super.url, {this.abortTrigger});
  @override
  final Future<void>? abortTrigger;
  final sending = Stopwatch();
  double? bodyStreamMs, bodyCompletedMs;
  @override
  http.ByteStream finalize() {
    final body = super.finalize();
    Stream<List<int>> measure() async* {
      final watch = Stopwatch()..start();
      try {
        yield* body;
      } finally {
        bodyStreamMs = watch.elapsedMicroseconds / 1000;
        bodyCompletedMs = sending.elapsedMicroseconds / 1000;
      }
    }

    return http.ByteStream(measure());
  }
}

/// A confirmed detector object sent with a scene description, so the model's
/// answer does not contradict what YOLO found. Built only from the app's fixed
/// class vocabulary ([SafetyService.spokenName]), never from free text.
class ObjectHint {
  const ObjectHint(this.className, this.side, this.count);

  /// SafetyService class key, e.g. `person`, `electrical pole`.
  final String className;

  /// `left`, `center` or `right`.
  final String side;
  final int count;

  static const maxHints = 8;
  static const _sides = {'left', 'center', 'right'};

  /// Groups (class, side) pairs, objects ahead first, at most [maxHints].
  static List<ObjectHint> summarize(Iterable<(String, String)> objects) {
    final counts = <(String, String), int>{};
    for (final object in objects) {
      if (SafetyService.spokenName(object.$1) == null ||
          !_sides.contains(object.$2)) {
        continue;
      }
      counts[object] = (counts[object] ?? 0) + 1;
    }
    final hints = [
      for (final entry in counts.entries)
        ObjectHint(entry.key.$1, entry.key.$2, entry.value.clamp(1, 9)),
    ];
    hints.sort((a, b) {
      final ahead = (a.side == 'center' ? 0 : 1).compareTo(
        b.side == 'center' ? 0 : 1,
      );
      if (ahead != 0) return ahead;
      final count = b.count.compareTo(a.count);
      return count != 0 ? count : a.wire.compareTo(b.wire);
    });
    return List.unmodifiable(hints.take(maxHints));
  }

  /// Website form: `person:center:2`.
  String get wire => '$className:$side:$count';

  /// Russian form for the LAN model: «человек впереди (2)».
  String get spoken {
    final where = switch (side) {
      'left' => 'слева',
      'right' => 'справа',
      _ => 'впереди',
    };
    return '${SafetyService.spokenName(className)} $where'
        '${count > 1 ? ' ($count)' : ''}';
  }

  /// Appended to the LAN question (the server accepts at most 500
  /// characters): the list and how to use it. Drops hints past [maxLength].
  /// The detector can be wrong, so the model is told to name a listed object
  /// only when it sees it itself (an earlier "must not contradict" wording
  /// pushed it to describe the detector's false positives).
  static String questionSuffix(List<ObjectHint> hints, {int maxLength = 400}) {
    const rule =
        ' Детектор может ошибаться: упоминай эти объекты, '
        'только если сам видишь их на снимке.';
    const lead = ' Детектор препятствий на телефоне уверенно видит: ';
    final parts = <String>[];
    for (final hint in hints) {
      final next = [...parts, hint.spoken].join(', ');
      if (lead.length + next.length + 1 + rule.length > maxLength) break;
      parts.add(hint.spoken);
    }
    return parts.isEmpty ? '' : '$lead${parts.join(', ')}.$rule';
  }
}

class VlmFrame {
  VlmFrame(
    this.jpeg,
    this.capturedAt, {
    this.preprocessingMs = 0,
    this.acquisitionMs = 0,
    this.task = VlmTask.describe,
    this.objects = const [],
    this.evidence,
  });
  final Uint8List jpeg;
  final VlmTask task;

  /// What the detector confirmed when the frame was taken; describe only.
  final List<ObjectHint> objects;

  /// Detector classes seen around this frame (any box the decoder keeps):
  /// a description sentence naming a checked object outside this set is not
  /// spoken. Null means no detector data, and then nothing is checked. A LAN
  /// backend adds what the server's own detector found on the same frame.
  Set<String>? evidence;
  final DateTime capturedAt;
  final double preprocessingMs;
  final double acquisitionMs;
}

/// A backend failure with its own explanation for the user.
abstract interface class SpokenVlmError {
  String get spokenMessage;
}

/// Called with each finished sentence of an answer while the backend is
/// still receiving the rest. A backend calls it only after it has checked that
/// the reply belongs to this request and frame.
typedef VlmSentenceSink = void Function(String sentence);

abstract interface class VlmBackend {
  /// The whole result once the answer is complete. A streaming backend also
  /// passes every sentence to [onSentence] as soon as it arrives; the others
  /// never call it.
  Future<Map<String, dynamic>> describe(
    VlmFrame frame,
    String requestId,
    Future<void> abort, {
    VlmSentenceSink? onSentence,
  });
  Future<void> cancel(String requestId);
  void dispose();
}

class HttpVlmBackend implements VlmBackend {
  HttpVlmBackend(Uri baseUrl, {http.Client? client})
    : this.configured(() => baseUrl, client: client);
  HttpVlmBackend.configured(
    this._resolveBaseUrl, {
    http.Client? client,
    this.canRequest,
    this.onFailure,
  }) : _client = client ?? TlsPins.instance.client();
  final Uri Function() _resolveBaseUrl;
  Uri get baseUrl => _resolveBaseUrl();
  final http.Client _client;
  final bool Function()? canRequest;
  final void Function()? onFailure;
  final _requestUrls = <String, Uri>{};

  /// The PC server streams one JSON line per event when asked for this;
  /// an older server ignores the header and answers with one JSON object.
  static const ndjson = 'application/x-ndjson';
  static const _maxResponseBytes = 16384;

  @override
  Future<Map<String, dynamic>> describe(
    VlmFrame frame,
    String requestId,
    Future<void> abort, {
    VlmSentenceSink? onSentence,
  }) async {
    if (canRequest?.call() == false) {
      throw StateError('LAN disabled or unavailable');
    }
    final requestBaseUrl = baseUrl;
    _requestUrls[requestId] = requestBaseUrl;
    try {
      final preparation = Stopwatch()..start();
      final request =
          _MeasuredMultipartRequest(
              'POST',
              requestBaseUrl.resolve('/vlm/describe'),
              abortTrigger: abort,
            )
            ..followRedirects = false
            ..headers['Accept'] = '$ndjson, application/json'
            ..fields.addAll({
              'request_id': requestId,
              // Selects the server's filter rules (distances stay in signs).
              'task': frame.task.name,
              'question':
                  frame.task.question +
                  (frame.task == VlmTask.describe
                      ? ObjectHint.questionSuffix(frame.objects)
                      : ''),
              'captured_at': frame.capturedAt.toUtc().toIso8601String(),
              // The server checks the description against these classes
              // together with its own detector's (describe only).
              if (frame.task == VlmTask.describe && frame.evidence != null)
                'evidence': (frame.evidence!.toList()..sort()).join(','),
            })
            ..files.add(
              http.MultipartFile.fromBytes(
                'image',
                frame.jpeg,
                filename: 'frame.jpg',
                contentType: MediaType('image', 'jpeg'),
              ),
            );
      final prepareMs = preparation.elapsedMicroseconds / 1000;
      final network = Stopwatch()..start();
      request.sending.start();
      final response = await _client.send(request);
      final headersMs = network.elapsedMicroseconds / 1000;
      final receive = Stopwatch()..start();
      Map<String, double> transport() => {
        'multipart_prepare_ms': prepareMs,
        // send() includes upload, network and backend wait; not upload-only.
        'request_to_headers_ms': headersMs,
        'request_body_stream_ms': ?request.bodyStreamMs,
        if (request.bodyCompletedMs != null)
          'body_to_headers_ms': (headersMs - request.bodyCompletedMs!).clamp(
            0.0,
            headersMs,
          ),
        'response_body_ms': receive.elapsedMicroseconds / 1000,
      };
      if (response.statusCode == 200 &&
          (response.headers['content-type'] ?? '').startsWith(ndjson)) {
        double? firstSentenceMs;
        final result = await _readEvents(response, frame, requestId, (
          sentence,
        ) {
          firstSentenceMs ??= network.elapsedMicroseconds / 1000;
          onSentence?.call(sentence);
        });
        return {
          ...result,
          'client_transport': {
            ...transport(),
            'first_sentence_ms': ?firstSentenceMs,
          },
        };
      }
      final bytes = <int>[];
      await for (final chunk in response.stream) {
        bytes.addAll(chunk);
        if (bytes.length > _maxResponseBytes) {
          throw const FormatException('Oversized VLM response');
        }
      }
      if (response.statusCode != 200) {
        throw StateError('VLM HTTP ${response.statusCode}');
      }
      return {
        ...Map<String, dynamic>.from(jsonDecode(utf8.decode(bytes)) as Map),
        'client_transport': transport(),
      };
    } on http.RequestAbortedException {
      rethrow; // User/lifecycle cancellation is not a failed LAN connection.
    } catch (_) {
      onFailure?.call();
      rethrow;
    } finally {
      _requestUrls.remove(requestId);
    }
  }

  /// Reads `start`, `sentence`… and `done` lines. A sentence is passed on
  /// only after `start` named this request and frame; `error` throws.
  static Future<Map<String, dynamic>> _readEvents(
    http.StreamedResponse response,
    VlmFrame frame,
    String requestId,
    VlmSentenceSink onSentence,
  ) async {
    var received = 0, started = false;
    final lines = response.stream
        .map((chunk) {
          received += chunk.length;
          if (received > _maxResponseBytes) {
            throw const FormatException('Oversized VLM response');
          }
          return chunk;
        })
        .transform(utf8.decoder)
        .transform(const LineSplitter());
    await for (final line in lines) {
      if (line.trim().isEmpty) continue;
      final event = jsonDecode(line);
      if (event is! Map<String, dynamic>) {
        throw const FormatException('Invalid VLM event');
      }
      switch (event['type']) {
        case 'start':
          final capturedAt = DateTime.tryParse(
            event['captured_at'] as String? ?? '',
          );
          if (event['request_id'] != requestId ||
              capturedAt?.toUtc() != frame.capturedAt.toUtc()) {
            throw const FormatException('Invalid or stale VLM result');
          }
          // What the server's detector saw (with the phone's classes): the
          // phone checks every sentence against the same set.
          addEvidence(frame, event['evidence']);
          started = true;
        case 'sentence' when started && event['text'] is String:
          onSentence(event['text'] as String);
        case 'done' when started:
          return Map<String, dynamic>.of(event)..remove('type');
        case 'error':
          throw StateError('VLM HTTP ${event['status']}');
        default:
          throw const FormatException('Unexpected VLM event');
      }
    }
    throw const FormatException('Incomplete VLM stream');
  }

  /// Adds the detector classes a LAN server reports for a description
  /// (`evidence`, a list of class keys) to [frame]'s evidence.
  static void addEvidence(VlmFrame frame, Object? evidence) {
    if (frame.task != VlmTask.describe || evidence is! List) return;
    frame.evidence = {
      ...?frame.evidence,
      for (final name in evidence.take(40))
        if (name is String && name.length <= 40) name,
    };
  }

  @override
  Future<void> cancel(String requestId) async {
    final requestBaseUrl = _requestUrls.remove(requestId);
    if (canRequest?.call() == false || requestBaseUrl == null) return;
    final abort = Completer<void>();
    try {
      await (() async {
        final request = http.AbortableRequest(
          'DELETE',
          requestBaseUrl.resolve('/vlm/requests/$requestId'),
          abortTrigger: abort.future,
        )..followRedirects = false;
        final response = await _client.send(request);
        await response.stream.drain<void>();
      })().timeout(const Duration(seconds: 2));
    } catch (_) {
      /* Cancellation remains local even when the LAN is lost. */
    } finally {
      if (!abort.isCompleted) abort.complete();
    }
  }

  @override
  void dispose() => _client.close();
}

/// The classes a description was checked against, for measurements; null
/// when it was not checked.
List<String>? _evidenceList(VlmFrame frame) =>
    frame.evidence == null ? null : (frame.evidence!.toList()..sort());

/// Russian words in a description; read and bus answers may be a number.
RegExp _language(VlmTask task) =>
    RegExp(task == VlmTask.describe ? r'[а-яА-ЯёЁ]' : r'[а-яА-ЯёЁ0-9]');
const _maxSpoken = 600;

/// The sentences of a streamed answer that passed the phone filter; only
/// the first sentences up to the task's limit count (a server that applies
/// the same rules sends no more).
class _StreamedAnswer {
  _StreamedAnswer(this.frame);
  final VlmFrame frame;
  VlmTask get task => frame.task;
  final kept = <String>[];
  final droppedRules = <String>[];
  var filterUs = 0;
  var _seen = 0;
  bool get started => kept.isNotEmpty;
  String get text => kept.join(' ');

  /// The sentence as spoken, or null when it is dropped. The first one of a
  /// description gets the "На снимке" prefix.
  String? add(String sentence) {
    final watch = Stopwatch()..start();
    try {
      final limit = VlmFilterRules.current.sentenceLimit(task.name);
      if (limit != null && ++_seen > limit) {
        droppedRules.add(VlmFilterRules.sentenceLimitRule);
        return null;
      }
      // Read at every sentence: the server's detector classes arrive with
      // the stream's `start` event.
      final filtered = VlmAnswerFilter.clean(
        sentence,
        task,
        null,
        frame.evidence,
      );
      droppedRules.addAll(filtered.droppedRules);
      final own = filtered.text;
      if (own == null || !_language(task).hasMatch(own)) return null;
      final spoken = kept.isEmpty
          ? VlmAnswerFilter.spoken(filtered, task)!
          : own;
      if ([...kept, spoken].join(' ').length > _maxSpoken) return null;
      kept.add(spoken);
      return spoken;
    } finally {
      filterUs += watch.elapsedMicroseconds;
    }
  }
}

/// Speaks streamed parts in order without losing one: the TTS service keeps
/// a single queued reply and a newer reply replaces it, so the next part is
/// handed over only when the previous one has been said, joined with
/// everything that arrived meanwhile.
class _SpeechQueue {
  _SpeechQueue(this._speak);
  final Future<void> Function(String text) _speak;
  final _pending = <String>[];
  var _busy = false;
  Completer<void> _idle = Completer<void>()..complete();
  Object? _error;

  void add(String text) {
    _pending.add(text);
    if (_busy) return;
    _busy = true;
    _idle = Completer<void>();
    unawaited(_drain());
  }

  Future<void> _drain() async {
    try {
      while (_pending.isNotEmpty) {
        final text = _pending.join(' ');
        _pending.clear();
        await _speak(text);
      }
    } catch (error) {
      _pending.clear();
      _error = error;
    } finally {
      _busy = false;
      _idle.complete();
    }
  }

  /// Completes when every part has been said; rethrows a speech failure.
  Future<void> get done async {
    while (_busy) {
      await _idle.future;
    }
    final error = _error;
    if (error != null) throw error;
  }
}

class VlmService {
  VlmService({
    required this.backend,
    required this.capture,
    required this.speak,
    required this.cancelSpeech,
    DateTime Function()? clock,
    this.timeout = const Duration(seconds: 50),
    this.canRequest,
    this.maxSnapshotAge = const Duration(seconds: 60),
  }) : _clock = clock ?? DateTime.now;
  final VlmBackend backend;
  final Future<VlmFrame> Function() capture;
  final Future<void> Function(
    String text,
    Object owner,
    bool Function() isCurrent,
  )
  speak;
  final void Function(Object owner) cancelSpeech;
  final DateTime Function() _clock;
  final Duration timeout;
  final bool Function()? canRequest;
  final Duration maxSnapshotAge;
  VlmState state = VlmState.idle;
  String statusText = '', description = '';
  Map<String, dynamic>? lastMeasurement;
  void Function()? onChanged;

  /// Field-test log: `request` (handed to the network), `sentence` (the first
  /// one fit to be spoken; the whole answer when the backend does not
  /// stream), `error`. Observes only.
  void Function(String moment, {Object? error})? onTrace;
  int _epoch = 0;
  bool _disposed = false;
  Completer<void>? _abort;
  String? _requestId;
  Object? _speechOwner;
  bool get isBusy =>
      state == VlmState.capturing ||
      state == VlmState.processing ||
      state == VlmState.speaking;

  /// Nothing has been received yet. Once the answer is being spoken it is on
  /// the phone, and a lost server must not cut it short.
  bool get isWaitingForAnswer => isBusy && state != VlmState.speaking;
  void _state(VlmState value, String message) {
    state = value;
    statusText = message;
    onChanged?.call();
  }

  void recordSpeechStart(Object? owner, Map<String, double> metrics) {
    if (owner != null &&
        identical(owner, _speechOwner) &&
        lastMeasurement != null) {
      // A streamed answer is spoken in parts; the first part's start counts.
      for (final metric in metrics.entries) {
        lastMeasurement!.putIfAbsent(metric.key, () => metric.value);
      }
      onChanged?.call();
    }
  }

  /// Task of the running request; the capture callback reads it to choose
  /// resolution and crop.
  VlmTask activeTask = VlmTask.describe;

  Future<String?> describe({VlmTask task = VlmTask.describe}) async {
    if (_disposed || isBusy) return null;
    activeTask = task;
    if (canRequest?.call() == false) return null;
    final epoch = ++_epoch;
    bool current() => !_disposed && epoch == _epoch;
    final abort = Completer<void>();
    _abort = abort;
    final owner = Object();
    _speechOwner = owner;
    final id = 'vlm-${_clock().microsecondsSinceEpoch}-$epoch';
    _requestId = id;
    description = '';
    lastMeasurement = null;
    final watch = Stopwatch()..start();
    try {
      _state(VlmState.capturing, task.progress);
      final frame = await Future.any<VlmFrame?>([
        capture().timeout(const Duration(seconds: 3)),
        abort.future.then((_) => null),
      ]);
      if (!current() || frame == null) return null;
      final age = _clock().difference(frame.capturedAt);
      if (age.isNegative ||
          age > const Duration(milliseconds: 1500) ||
          frame.jpeg.isEmpty ||
          frame.jpeg.length > 768 * 1024 ||
          frame.task != task) {
        throw StateError('No fresh camera frame');
      }
      _state(VlmState.processing, task.progress);
      final httpWatch = Stopwatch()..start();
      bool fresh() =>
          current() && _clock().difference(frame.capturedAt) <= maxSnapshotAge;
      // A streaming backend hands over finished sentences while the model
      // still writes; each passes the phone filter and is spoken at once.
      final streamed = _StreamedAnswer(frame);
      final speech = _SpeechQueue(
        (text) => fresh() ? speak(text, owner, fresh) : Future<void>.value(),
      );
      DateTime? firstQueuedAt;
      void onSentence(String sentence) {
        if (!fresh()) return;
        final text = streamed.add(sentence);
        if (text == null) return;
        if (firstQueuedAt == null) {
          onTrace?.call('sentence');
          firstQueuedAt = _clock();
          lastMeasurement = {
            'first_sentence_ms': watch.elapsedMicroseconds / 1000,
            'tts_queued_at': firstQueuedAt!.toUtc().toIso8601String(),
          };
        }
        description = streamed.text;
        _state(VlmState.speaking, description);
        speech.add(text);
      }

      Map<String, dynamic>? result;
      Object? streamError;
      try {
        onTrace?.call('request');
        result = await Future.any<Map<String, dynamic>?>([
          backend.describe(frame, id, abort.future, onSentence: onSentence),
          abort.future.then((_) => null),
        ]).timeout(timeout);
      } catch (error) {
        // Sentences already spoken stand: an answer cut short is not
        // followed by "unavailable".
        if (!current() || !streamed.started) rethrow;
        streamError = error;
        if (!abort.isCompleted) abort.complete();
        unawaited(backend.cancel(id));
      }
      if (!current()) return null;
      if (streamed.started) {
        lastMeasurement = {
          ...?result,
          // First-sentence and speech-start times measured meanwhile.
          ...lastMeasurement!,
          'http_ms': httpWatch.elapsedMicroseconds / 1000,
          'capture_preprocessing_ms': frame.preprocessingMs,
          'frame_acquisition_ms': frame.acquisitionMs,
          'jpeg_bytes': frame.jpeg.length,
          'streamed_sentences': streamed.kept.length,
          'filtered_sentences': streamed.droppedRules.length,
          'filter_rules': streamed.droppedRules,
          'filter_ms': streamed.filterUs / 1000,
          'evidence': _evidenceList(frame),
          'full_response_ms': watch.elapsedMicroseconds / 1000,
          if (streamError != null) 'stream_error': '$streamError',
        };
        await speech.done;
        if (!current()) return null;
        lastMeasurement!['tts_queue_and_speech_ms'] =
            _clock().difference(firstQueuedAt!).inMicroseconds / 1000;
        _state(VlmState.idle, description);
        return description;
      }
      if (result == null) return null;
      if (_clock().difference(frame.capturedAt) > maxSnapshotAge) {
        throw const FormatException('Expired VLM snapshot');
      }
      final raw = (result['description'] as String?)?.trim() ?? '';
      if (result['request_id'] != id ||
          result['status'] != 'success' ||
          DateTime.tryParse(result['captured_at'] as String? ?? '')?.toUtc() !=
              frame.capturedAt.toUtc() ||
          raw.isEmpty ||
          raw.length > 1200) {
        throw const FormatException('Invalid or stale VLM result');
      }
      // A LAN server checked its answer with its own detector's classes too.
      HttpVlmBackend.addEvidence(frame, result['evidence']);
      // Every backend's answer passes the same phone-side safety filter,
      // right before speech; its time is part of the measured response.
      final filterWatch = Stopwatch()..start();
      final filtered = VlmAnswerFilter.clean(raw, task, null, frame.evidence);
      final spoken = VlmAnswerFilter.spoken(filtered, task);
      filterWatch.stop();
      final text = filtered.text;
      // A description with every sentence removed is still an answer:
      // "Описание недоступно". Text reading with nothing left is an error.
      if (spoken == null ||
          (text != null &&
              (text.length > _maxSpoken || !_language(task).hasMatch(text)))) {
        throw const FormatException('Invalid or stale VLM result');
      }
      description = spoken;
      onTrace?.call('sentence');
      lastMeasurement = {
        ...result,
        'http_ms': httpWatch.elapsedMicroseconds / 1000,
        'capture_preprocessing_ms': frame.preprocessingMs,
        'frame_acquisition_ms': frame.acquisitionMs,
        'jpeg_bytes': frame.jpeg.length,
        'filtered_sentences': filtered.dropped,
        'filter_rules': filtered.droppedRules,
        'filter_ms': filterWatch.elapsedMicroseconds / 1000,
        'evidence': _evidenceList(frame),
        'full_response_ms': watch.elapsedMicroseconds / 1000,
      };
      _state(VlmState.speaking, description);
      final queuedAt = _clock();
      lastMeasurement!['tts_queued_at'] = queuedAt.toUtc().toIso8601String();
      await speak(
        description,
        owner,
        () =>
            current() &&
            _clock().difference(frame.capturedAt) <= maxSnapshotAge,
      );
      if (!current()) return null;
      lastMeasurement!['tts_queue_and_speech_ms'] =
          _clock().difference(queuedAt).inMicroseconds / 1000;
      _state(VlmState.idle, description);
      return description;
    } catch (error) {
      if (!current()) return null;
      onTrace?.call('error', error: error);
      if (!abort.isCompleted) abort.complete();
      unawaited(backend.cancel(id));
      final message = error is SpokenVlmError
          ? error.spokenMessage
          : 'Подробное описание сейчас недоступно';
      _state(VlmState.error, message);
      try {
        await speak(message, owner, current);
      } catch (_) {
        // TTS owns its recovery; a failed fallback must not escape a UI callback.
      }
      return null;
    } finally {
      if (current()) {
        _abort = null;
        _requestId = null;
        _speechOwner = null;
      }
    }
  }

  void cancel() {
    ++_epoch; // Invalidate before any asynchronous network/native cleanup.
    final id = _requestId;
    _requestId = null;
    final abort = _abort;
    _abort = null;
    if (abort != null && !abort.isCompleted) abort.complete();
    final owner = _speechOwner;
    _speechOwner = null;
    if (owner != null) cancelSpeech(owner);
    if (id != null) unawaited(backend.cancel(id));
    if (!_disposed && isBusy) _state(VlmState.cancelled, 'Описание отменено');
  }

  void dispose() {
    if (_disposed) return;
    _disposed = true;
    cancel();
    backend.dispose();
  }
}
