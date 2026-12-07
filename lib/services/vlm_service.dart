import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:http/http.dart' as http;
import 'package:http_parser/http_parser.dart';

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
    describe => 'Опиши видимое окружение на русском языке в 2–4 предложениях.',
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
  static String questionSuffix(List<ObjectHint> hints, {int maxLength = 400}) {
    const rule =
        ' Описание не должно противоречить этому списку; '
        'не добавляй объектов, которых не видно.';
    const lead = ' Детектор препятствий на телефоне видит: ';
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
  const VlmFrame(
    this.jpeg,
    this.capturedAt, {
    this.preprocessingMs = 0,
    this.acquisitionMs = 0,
    this.task = VlmTask.describe,
    this.objects = const [],
  });
  final Uint8List jpeg;
  final VlmTask task;

  /// What the detector confirmed when the frame was taken; describe only.
  final List<ObjectHint> objects;
  final DateTime capturedAt;
  final double preprocessingMs;
  final double acquisitionMs;
}

/// A backend failure with its own explanation for the user.
abstract interface class SpokenVlmError {
  String get spokenMessage;
}

abstract interface class VlmBackend {
  Future<Map<String, dynamic>> describe(
    VlmFrame frame,
    String requestId,
    Future<void> abort,
  );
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
  @override
  Future<Map<String, dynamic>> describe(
    VlmFrame frame,
    String requestId,
    Future<void> abort,
  ) async {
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
            ..fields.addAll({
              'request_id': requestId,
              'question':
                  frame.task.question +
                  (frame.task == VlmTask.describe
                      ? ObjectHint.questionSuffix(frame.objects)
                      : ''),
              'captured_at': frame.capturedAt.toUtc().toIso8601String(),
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
      final bytes = <int>[];
      await for (final chunk in response.stream) {
        bytes.addAll(chunk);
        if (bytes.length > 16384) {
          throw const FormatException('Oversized VLM response');
        }
      }
      if (response.statusCode != 200) {
        throw StateError('VLM HTTP ${response.statusCode}');
      }
      return {
        ...Map<String, dynamic>.from(jsonDecode(utf8.decode(bytes)) as Map),
        'client_transport': {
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
        },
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
  int _epoch = 0;
  bool _disposed = false;
  Completer<void>? _abort;
  String? _requestId;
  Object? _speechOwner;
  bool get isBusy =>
      state == VlmState.capturing ||
      state == VlmState.processing ||
      state == VlmState.speaking;
  void _state(VlmState value, String message) {
    state = value;
    statusText = message;
    onChanged?.call();
  }

  void recordSpeechStart(Object? owner, Map<String, double> metrics) {
    if (owner != null &&
        identical(owner, _speechOwner) &&
        lastMeasurement != null) {
      lastMeasurement!.addAll(metrics);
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
      final result = await Future.any<Map<String, dynamic>?>([
        backend.describe(frame, id, abort.future),
        abort.future.then((_) => null),
      ]).timeout(timeout);
      if (!current() || result == null) return null;
      if (_clock().difference(frame.capturedAt) > maxSnapshotAge) {
        throw const FormatException('Expired VLM snapshot');
      }
      // Every backend's answer passes the same phone-side safety filter.
      final filtered = VlmAnswerFilter.clean(
        (result['description'] as String?)?.trim() ?? '',
        task,
      );
      final text = filtered.text ?? '';
      if (result['request_id'] != id ||
          result['status'] != 'success' ||
          DateTime.tryParse(result['captured_at'] as String? ?? '')?.toUtc() !=
              frame.capturedAt.toUtc() ||
          text.isEmpty ||
          text.length > 600 ||
          !RegExp(task == VlmTask.describe ? r'[а-яА-ЯёЁ]' : r'[а-яА-ЯёЁ0-9]')
              .hasMatch(text)) {
        throw const FormatException('Invalid or stale VLM result');
      }
      description = task != VlmTask.describe
          ? text
          : RegExp(
              r'^На (снимке|момент съ[её]мки)',
              caseSensitive: false,
            ).hasMatch(text)
          ? text
          : 'На снимке: $text';
      lastMeasurement = {
        ...result,
        'http_ms': httpWatch.elapsedMicroseconds / 1000,
        'capture_preprocessing_ms': frame.preprocessingMs,
        'frame_acquisition_ms': frame.acquisitionMs,
        'jpeg_bytes': frame.jpeg.length,
        'filtered_sentences': filtered.dropped,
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
