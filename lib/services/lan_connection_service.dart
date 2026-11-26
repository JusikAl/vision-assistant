import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:math';

import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:http/http.dart' as http;

enum LanState { offline, connecting, connected, vlmUnavailable, error }

/// Accept literal private IPv4 only: cleartext never leaves the selected LAN.
Uri parseLanAddress(String input) {
  final uri = Uri.parse(
    input.contains('://') ? input.trim() : 'http://${input.trim()}',
  );
  final address = InternetAddress.tryParse(uri.host);
  final bytes = address?.rawAddress;
  final private =
      bytes != null &&
      bytes.length == 4 &&
      (bytes[0] == 10 ||
          (bytes[0] == 172 && bytes[1] >= 16 && bytes[1] <= 31) ||
          (bytes[0] == 192 && bytes[1] == 168));
  if (!private ||
      uri.host == '10.0.2.2' ||
      uri.scheme != 'http' ||
      uri.userInfo.isNotEmpty ||
      uri.hasQuery ||
      uri.hasFragment ||
      (uri.path.isNotEmpty && uri.path != '/') ||
      uri.port < 1 ||
      uri.port > 65535) {
    throw const FormatException(
      'Введите LAN IPv4:port, например 192.168.1.5:8000',
    );
  }
  return Uri(
    scheme: 'http',
    host: uri.host,
    port: uri.hasPort ? uri.port : 8000,
  );
}

abstract interface class LanAddressStore {
  Future<String?> read();
  Future<void> write(String address);
}

class PlatformLanAddressStore implements LanAddressStore {
  static const _channel = MethodChannel('navigation/lan');
  @override
  Future<String?> read() => _channel.invokeMethod<String>('readAddress');
  @override
  Future<void> write(String address) =>
      _channel.invokeMethod<void>('writeAddress', address);
}

class LanDiscovery {
  LanDiscovery({
    @visibleForTesting Future<RawDatagramSocket> Function()? socketFactory,
  }) : _socketFactory =
           socketFactory ??
           (() => RawDatagramSocket.bind(InternetAddress.anyIPv4, 0));
  final Future<RawDatagramSocket> Function() _socketFactory;
  Future<Uri?>? _finding;
  RawDatagramSocket? _socket;
  Completer<Uri?>? _pending;
  Future<Uri?> find() =>
      _finding ??= _find().whenComplete(() => _finding = null);

  Future<Uri?> _find() async {
    final random = Random.secure();
    final nonce = List.generate(
      16,
      (_) => random.nextInt(256).toRadixString(16).padLeft(2, '0'),
    ).join();
    final done = Completer<Uri?>();
    _pending = done;
    RawDatagramSocket? socket;
    StreamSubscription<RawSocketEvent>? subscription;
    try {
      socket = await _socketFactory();
      if (done.isCompleted) return null;
      _socket = socket;
      socket.broadcastEnabled = true;
      subscription = socket.listen(
        (event) {
          if (event != RawSocketEvent.read || done.isCompleted) return;
          final packet = socket!.receive();
          if (packet == null || packet.data.length > 512 || done.isCompleted) {
            return;
          }
          try {
            final data = jsonDecode(utf8.decode(packet.data)) as Map;
            if (data['service'] == 'navi-vlm-v1' &&
                data['nonce'] == nonce &&
                data['port'] is int) {
              done.complete(
                parseLanAddress('${packet.address.address}:${data['port']}'),
              );
            }
          } catch (_) {
            /* Ignore unrelated/malformed datagrams. */
          }
        },
        onError: (Object _) {
          if (!done.isCompleted) done.complete(null);
        },
      );
      socket.send(
        utf8.encode('NAVI_VLM_DISCOVER $nonce'),
        InternetAddress('255.255.255.255'),
        8001,
      );
      return await done.future.timeout(
        const Duration(seconds: 2),
        onTimeout: () => null,
      );
    } catch (_) {
      return null;
    } finally {
      if (!done.isCompleted) done.complete(null);
      await subscription?.cancel();
      socket?.close();
      if (identical(_pending, done)) {
        _socket = null;
        _pending = null;
      }
    }
  }

  void cancel() {
    _socket?.close();
    final pending = _pending;
    if (pending != null && !pending.isCompleted) pending.complete(null);
  }
}

class LanConnectionService extends ChangeNotifier {
  LanConnectionService({
    required this.store,
    required this.discover,
    this.cancelDiscovery,
    http.Client? client,
    this.enabled = true,
    this.healthTimeout = const Duration(seconds: 3),
  }) : _client = client ?? http.Client();
  final LanAddressStore store;
  final Future<Uri?> Function() discover;
  final void Function()? cancelDiscovery;
  final http.Client _client;
  final Duration healthTimeout;
  bool enabled;
  LanState state = LanState.offline;
  Uri? address;
  String? error;
  bool _disposed = false, _checking = false;
  bool _foreground = true;
  String? _savedAddress;
  (LanState, bool, Uri?, String?)? _published;
  int _epoch = 0, _failures = 0;
  Timer? _retry;
  Completer<void>? _abort;
  bool get _active => !_disposed && enabled && _foreground;
  bool get available => _active && state == LanState.connected;
  String get label => switch (state) {
    LanState.offline =>
      enabled ? 'OFFLINE · Сервер не найден' : 'OFFLINE · Сеть отключена',
    LanState.connecting => 'CONNECTING · Подключение',
    LanState.connected => 'CONNECTED · VLM готова',
    LanState.vlmUnavailable => 'VLM_UNAVAILABLE · Ollama или модель недоступна',
    LanState.error => 'ERROR · ${error ?? 'Ошибка соединения'}',
  };
  void _set(LanState next) {
    state = next;
    final snapshot = (state, enabled, address, error);
    if (!_disposed && _published != snapshot) {
      _published = snapshot;
      notifyListeners();
    }
  }

  Future<void> start() async {
    final epoch = _epoch;
    try {
      final saved = await store.read();
      if (_disposed || epoch != _epoch) return;
      if (saved != null) {
        address = parseLanAddress(saved);
        _savedAddress = address.toString();
      }
    } catch (_) {
      /* Missing/invalid saved address: discover or enter manually. */
    }
    if (!_disposed && epoch == _epoch) await check();
  }

  void setEnabled(bool value) {
    if (enabled == value || _disposed) return;
    enabled = value;
    ++_epoch;
    _retry?.cancel();
    if (!value) cancelDiscovery?.call();
    _abortCheck();
    _set(LanState.offline);
    if (value) unawaited(check());
  }

  Future<void> connect(String value) async {
    if (_disposed) return;
    final parsed = parseLanAddress(value);
    ++_epoch;
    _abortCheck();
    cancelDiscovery?.call();
    address = parsed;
    _set(LanState.offline);
    _failures = 0;
    // check() in progress schedules the new address after cancellation.
    await check();
  }

  Future<void> check() async {
    if (!_active || _checking) return;
    _retry?.cancel();
    _checking = true;
    final epoch = _epoch;
    final abort = Completer<void>();
    _abort = abort;
    bool current() => _active && epoch == _epoch;
    if (state != LanState.connected && state != LanState.vlmUnavailable) {
      _set(LanState.connecting);
    }
    try {
      final candidate = address == null || _failures >= 2
          ? await discover() ?? address
          : address;
      if (!current()) return;
      if (candidate == null) {
        _set(LanState.offline);
        _failures++;
        return;
      }
      address = parseLanAddress(candidate.toString());
      final request = http.AbortableRequest(
        'GET',
        address!.resolve('/health'),
        abortTrigger: abort.future,
      )..followRedirects = false;
      final result = await (() async {
        final response = await _client.send(request);
        final bytes = <int>[];
        await for (final chunk in response.stream) {
          bytes.addAll(chunk);
          if (bytes.length > 65536) {
            throw const FormatException('Oversized health response');
          }
        }
        if (response.statusCode != 200) {
          throw HttpException('HTTP ${response.statusCode}');
        }
        return jsonDecode(utf8.decode(bytes)) as Map;
      })().timeout(healthTimeout);
      if (!current()) return;
      if (result['status'] != 'ok' ||
          result['vlm_available'] is! bool ||
          result['model'] != 'qwen3-vl:2b-instruct') {
        throw const FormatException('Несовместимый сервер');
      }
      _failures = 0;
      error = null;
      try {
        final verifiedAddress = address.toString();
        if (_savedAddress != verifiedAddress) {
          await store.write(verifiedAddress);
          _savedAddress = verifiedAddress;
        }
      } catch (_) {
        error = 'Не удалось сохранить адрес сервера';
      }
      if (current()) {
        _set(
          result['vlm_available'] == true
              ? LanState.connected
              : LanState.vlmUnavailable,
        );
      }
    } catch (e) {
      if (current()) {
        _failures++;
        final offline =
            e is SocketException ||
            e is TimeoutException ||
            e is http.ClientException;
        error = offline
            ? null
            : e is FormatException
            ? e.message.toString()
            : 'Проверьте адрес и доступ к серверу';
        _set(offline ? LanState.offline : LanState.error);
      }
    } finally {
      if (!abort.isCompleted) abort.complete();
      _checking = false;
      if (identical(_abort, abort)) _abort = null;
      _scheduleCheck(immediate: epoch != _epoch && _failures == 0);
    }
  }

  void _abortCheck() {
    _retry?.cancel();
    if (_abort?.isCompleted == false) _abort!.complete();
  }

  void _scheduleCheck({bool immediate = false}) {
    _retry?.cancel();
    if (!_active || _checking) return;
    final seconds = immediate
        ? 0
        : _failures == 0
        ? 15
        : min(60, 2 << min(_failures - 1, 5));
    _retry = Timer(Duration(seconds: seconds), () => unawaited(check()));
  }

  void setForeground(bool value) {
    if (_disposed || _foreground == value) return;
    _foreground = value;
    ++_epoch;
    _abortCheck();
    if (!value) cancelDiscovery?.call();
    if (value) unawaited(check());
  }

  void reportFailure() {
    if (!_active) return;
    ++_epoch;
    _abortCheck();
    _failures++;
    _set(LanState.offline);
    _scheduleCheck();
  }

  @override
  void dispose() {
    _disposed = true;
    ++_epoch;
    _abortCheck();
    _client.close();
    cancelDiscovery?.call();
    super.dispose();
  }
}
