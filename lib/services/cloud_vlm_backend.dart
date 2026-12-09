import 'dart:async';
import 'dart:convert';

import 'package:http/http.dart' as http;
import 'package:http_parser/http_parser.dart';

import 'cloud_access.dart';
import 'vlm_service.dart';

/// Sends one camera frame to the project website, which asks Claude with
/// the server's key (web/mobile_api). The app holds only a revocable device
/// key, so no Anthropic key ships inside the APK.
class CloudVlmBackend implements VlmBackend {
  CloudVlmBackend(this.access, {http.Client? client})
    : _client = client ?? http.Client();

  final CloudAccess access;
  final http.Client _client;

  static const maxDescription = 600;
  static const _maxReply = 64 * 1024;

  @override
  Future<Map<String, dynamic>> describe(
    VlmFrame frame,
    String requestId,
    Future<void> abort, {
    VlmSentenceSink? onSentence,
  }) async {
    if (!access.configured) throw StateError('Cloud access is not set up');
    final request =
        http.AbortableMultipartRequest(
            'POST',
            access.endpoint('describe/'),
            abortTrigger: abort,
          )
          ..followRedirects = false
          ..headers.addAll(access.headers)
          ..fields['task'] = frame.task.name
          ..fields.addAll({
            // The website checks these against its own allow-list.
            if (frame.task == VlmTask.describe && frame.objects.isNotEmpty)
              'objects': frame.objects.map((o) => o.wire).join(','),
          })
          ..files.add(
            http.MultipartFile.fromBytes(
              'image',
              frame.jpeg,
              filename: 'frame.jpg',
              contentType: MediaType('image', 'jpeg'),
            ),
          );
    final watch = Stopwatch()..start();
    final http.StreamedResponse response;
    final List<int> bytes;
    try {
      response = await _client.send(request);
      bytes = await response.stream.toBytes();
    } on http.RequestAbortedException {
      rethrow;
    } on http.ClientException {
      throw const CloudVlmException(0, 'network');
    }
    if (bytes.length > _maxReply) {
      throw CloudVlmException(response.statusCode, 'oversized');
    }
    final body = _decode(bytes);
    if (response.statusCode != 200) {
      throw CloudVlmException(
        response.statusCode,
        '${body?['error'] ?? 'unknown'}',
      );
    }
    final text = body?['description'];
    if (text is! String || text.trim().isEmpty) {
      throw const CloudVlmException(502, 'empty_answer');
    }
    return {
      'request_id': requestId,
      'status': 'success',
      'captured_at': frame.capturedAt.toUtc().toIso8601String(),
      'description': shorten(text),
      'provider': 'claude',
      'model': body!['model'],
      'stop_reason': body['stop_reason'],
      'cloud_ms': watch.elapsedMicroseconds / 1000,
    };
  }

  /// Keeps whole sentences within [maxDescription] characters.
  static String shorten(String text) {
    final clean = text
        .replaceAll(RegExp(r'[*#_`]'), '')
        .replaceAll(RegExp(r'\s+'), ' ');
    if (clean.length <= maxDescription) return clean.trim();
    final cut = clean.substring(0, maxDescription);
    final end = cut.lastIndexOf(RegExp(r'[.!?…]'));
    return (end > 100 ? cut.substring(0, end + 1) : cut).trim();
  }

  static Map<String, dynamic>? _decode(List<int> bytes) {
    try {
      final data = jsonDecode(utf8.decode(bytes));
      return data is Map<String, dynamic> ? data : null;
    } catch (_) {
      return null;
    }
  }

  /// The website has no per-request cancel: aborting the HTTP request
  /// (via the abort future) closes it, and the server drops the reply.
  @override
  Future<void> cancel(String requestId) async {}

  @override
  void dispose() => _client.close();
}

class CloudVlmException implements Exception, SpokenVlmError {
  const CloudVlmException(this.status, this.type);
  final int status;
  final String type;

  /// Short Russian explanation for the user.
  @override
  String get spokenMessage => switch ((status, type)) {
    (0, _) => 'Нет связи с сервисом описания. Проверьте интернет',
    (_, 'refusal') => 'Модель отказалась описывать этот снимок',
    (401, _) => 'Ключ устройства не принят. Проверьте облачные функции',
    (403, _) => 'Облачное описание не разрешено для этого аккаунта',
    (429, _) => 'Слишком много запросов. Попробуйте через минуту',
    (503, 'not_configured' || 'server_key_rejected') =>
      'Облачное описание на сервере не настроено',
    (504, _) => 'Сервис описания не ответил вовремя',
    _ when status >= 500 => 'Сервис описания временно недоступен',
    _ => 'Подробное описание сейчас недоступно',
  };

  @override
  String toString() => 'CloudVlmException($status, $type)';
}

/// Claude (through the website) first; when it fails or is too slow and the
/// LAN server is reachable, the local Qwen3-VL 2B answers instead.
///
/// With [hedgeAfter], a primary that is still silent after that time does not
/// lose its work: the secondary starts alongside it and the first good answer
/// is spoken, the other request is aborted. With streaming backends the first
/// to deliver a sentence wins.
class FallbackVlmBackend implements VlmBackend {
  FallbackVlmBackend({
    required this.primary,
    required this.secondary,
    required this.primaryEnabled,
    required this.secondaryAvailable,
    this.primaryTimeout = const Duration(seconds: 20),
    this.hedgeAfter,
    this.secondaryAccepts = _any,
    this.primaryName = 'claude',
    this.secondaryName = 'qwen',
  });

  static bool _any(VlmFrame _) => true;

  final VlmBackend primary, secondary;
  final bool Function() primaryEnabled, secondaryAvailable;
  final Duration primaryTimeout;

  /// Start the secondary in parallel once the primary is this slow; null
  /// keeps the plain sequential fallback.
  final Duration? hedgeAfter;

  /// Tasks the secondary can serve (offline OCR cannot describe a scene).
  final bool Function(VlmFrame frame) secondaryAccepts;
  final String primaryName, secondaryName;

  /// Which backend produced the last description.
  String? lastProvider;

  @override
  Future<Map<String, dynamic>> describe(
    VlmFrame frame,
    String requestId,
    Future<void> abort, {
    VlmSentenceSink? onSentence,
  }) async {
    final secondaryOk = secondaryAvailable() && secondaryAccepts(frame);
    if (!primaryEnabled()) {
      if (secondaryOk) {
        return _secondary(frame, requestId, abort, onSentence);
      }
      throw StateError('No description backend is available');
    }
    if (hedgeAfter != null && secondaryOk) {
      return _hedged(frame, requestId, abort, hedgeAfter!, onSentence);
    }
    // The primary gets its own abort signal: the caller's abort, or the
    // timeout. A plain Future.timeout would leave the request running (and
    // billed) in the background while the secondary answers.
    final cut = Completer<void>();
    void stop() {
      if (!cut.isCompleted) cut.complete();
    }

    var callerAborted = false;
    unawaited(
      abort.then(
        (_) {
          callerAborted = true;
          stop();
        },
        onError: (Object _) {
          callerAborted = true;
          stop();
        },
      ),
    );
    // Once the primary has spoken a sentence it owns the answer: a later
    // failure ends it instead of starting a second answer.
    var spoke = false;
    try {
      final result = await primary
          .describe(
            frame,
            requestId,
            cut.future,
            onSentence: onSentence == null
                ? null
                : (sentence) {
                    spoke = true;
                    onSentence(sentence);
                  },
          )
          .timeout(
            primaryTimeout,
            onTimeout: () {
              stop();
              throw TimeoutException('primary', primaryTimeout);
            },
          );
      lastProvider = primaryName;
      return result;
    } catch (_) {
      // A cancel by the caller is final; the timeout abort falls back.
      if (callerAborted || !secondaryOk || spoke) rethrow;
      return _fallback(frame, requestId, abort, onSentence);
    } finally {
      stop();
    }
  }

  Future<Map<String, dynamic>> _hedged(
    VlmFrame frame,
    String requestId,
    Future<void> abort,
    Duration hedge,
    VlmSentenceSink? onSentence,
  ) {
    final done = Completer<Map<String, dynamic>>();
    final cutPrimary = Completer<void>(), cutSecondary = Completer<void>();
    void stop(Completer<void> cut) {
      if (!cut.isCompleted) cut.complete();
    }

    var callerAborted = false, primaryFailed = false, secondaryFailed = false;
    Timer? timer;
    var secondaryStarted = false;
    // 1: primary, 2: secondary. The first backend to speak a sentence (or,
    // without streaming, to answer) owns the request; the other is stopped.
    var winner = 0;
    void fail(Object error, StackTrace stack) {
      if (done.isCompleted) return;
      timer?.cancel();
      stop(cutPrimary);
      stop(cutSecondary);
      done.completeError(error, stack);
    }

    void win(int who) {
      if (winner != 0) return;
      winner = who;
      timer?.cancel();
      if (who == 1) {
        if (secondaryStarted) {
          stop(cutSecondary);
          unawaited(secondary.cancel(requestId));
        }
      } else {
        stop(cutPrimary);
      }
    }

    VlmSentenceSink? relay(int who) => onSentence == null
        ? null
        : (sentence) {
            if (done.isCompleted || callerAborted) return;
            win(who);
            if (winner == who) onSentence(sentence);
          };

    void startSecondary() {
      if (secondaryStarted ||
          callerAborted ||
          done.isCompleted ||
          winner == 1) {
        return;
      }
      secondaryStarted = true;
      timer?.cancel();
      secondary
          .describe(frame, requestId, cutSecondary.future, onSentence: relay(2))
          .then(
            (result) {
              if (done.isCompleted || winner == 1) return;
              win(2);
              lastProvider = secondaryName;
              done.complete({...result, 'fallback_from': primaryName});
            },
            onError: (Object error, StackTrace stack) {
              secondaryFailed = true;
              if (primaryFailed || callerAborted || winner == 2) {
                fail(error, stack);
              }
            },
          );
    }

    void abortAll() {
      callerAborted = true;
      timer?.cancel();
      stop(cutPrimary);
      stop(cutSecondary);
    }

    unawaited(abort.then((_) => abortAll(), onError: (Object _) => abortAll()));
    timer = Timer(hedge, startSecondary);
    primary
        .describe(frame, requestId, cutPrimary.future, onSentence: relay(1))
        .timeout(
          primaryTimeout,
          onTimeout: () {
            stop(cutPrimary);
            throw TimeoutException('primary', primaryTimeout);
          },
        )
        .then(
          (result) {
            if (done.isCompleted || winner == 2) return;
            win(1);
            lastProvider = primaryName;
            done.complete(result);
          },
          onError: (Object error, StackTrace stack) {
            primaryFailed = true;
            if (callerAborted || secondaryFailed || winner == 1) {
              fail(error, stack);
            } else {
              startSecondary(); // no-op when it already runs
            }
          },
        );
    return done.future;
  }

  Future<Map<String, dynamic>> _fallback(
    VlmFrame frame,
    String requestId,
    Future<void> abort,
    VlmSentenceSink? onSentence,
  ) async => {
    ...await _secondary(frame, requestId, abort, onSentence),
    'fallback_from': primaryName,
  };

  Future<Map<String, dynamic>> _secondary(
    VlmFrame frame,
    String requestId,
    Future<void> abort,
    VlmSentenceSink? onSentence,
  ) async {
    final result = await secondary.describe(
      frame,
      requestId,
      abort,
      onSentence: onSentence,
    );
    lastProvider = secondaryName;
    return result;
  }

  @override
  Future<void> cancel(String requestId) async {
    await Future.wait([primary.cancel(requestId), secondary.cancel(requestId)]);
  }

  @override
  void dispose() {
    primary.dispose();
    secondary.dispose();
  }
}
