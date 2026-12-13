import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:math';

import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:http/http.dart' as http;

import 'tls_pinning.dart';

enum LanState {
  unpaired,
  offline,
  connecting,
  connected,
  vlmUnavailable,
  error,
}

/// Finds the paired server: broadcast, or a unicast query to [target] (an
/// address typed by the user). Pins the certificate of a signed reply.
typedef LanDiscover = Future<Uri?> Function(
  String code, {
  InternetAddress? target,
});

/// Accept literal private IPv4 only, always https (pinned TLS, see
/// [TlsPins]); without a scheme the address is https.
Uri parseLanAddress(String input) {
  final uri = Uri.parse(
    input.contains('://') ? input.trim() : 'https://${input.trim()}',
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
      uri.scheme != 'https' ||
      uri.userInfo.isNotEmpty ||
      uri.hasQuery ||
      uri.hasFragment ||
      (uri.path.isNotEmpty && uri.path != '/') ||
      uri.port < 1 ||
      uri.port > 65535) {
    throw const FormatException(
      'Введите адрес LAN-сервера, например 192.168.1.5:8000',
    );
  }
  return Uri(
    scheme: 'https',
    host: uri.host,
    port: uri.hasPort ? uri.port : 8000,
  );
}

/// Saved form: `https://192.168.1.5:8000|<sha256>`.
String encodeLanAddress(Uri address, String pin) => '$address|$pin';

/// Throws on legacy http entries and entries without a valid pin.
(Uri, String) decodeLanAddress(String saved) {
  final parts = saved.split('|');
  if (parts.length != 2 || !TlsPins.isFingerprint(parts[1])) {
    throw const FormatException('Saved LAN address has no certificate pin');
  }
  return (parseLanAddress(parts.first), parts[1]);
}

/// Validates a discovery reply: right service and nonce, a TLS fingerprint,
/// and `auth` signed with the pairing [code]. Only then the certificate is
/// pinned, so even the first https request is verified and a machine that
/// does not know the code cannot pose as the server. Throws on malformed
/// addresses.
Uri? parseDiscoveryReply(
  Map<dynamic, dynamic> data, {
  required String nonce,
  required String host,
  required String code,
  required TlsPins pins,
}) {
  final port = data['port'], pin = data['tls_sha256'], auth = data['auth'];
  if (data['service'] != 'navi-vlm-v2' ||
      data['nonce'] != nonce ||
      port is! int ||
      pin is! String ||
      !TlsPins.isFingerprint(pin) ||
      auth is! String ||
      auth != discoverySignature(code, nonce, port, pin)) {
    return null;
  }
  final found = parseLanAddress('https://$host:$port');
  pins.pin(found.host, found.port, pin);
  return found;
}

abstract interface class LanAddressStore {
  Future<String?> read();
  Future<void> write(String address);
  Future<String?> readPairingCode();
  Future<void> writePairingCode(String? code);
}

class PlatformLanAddressStore implements LanAddressStore {
  static const _channel = MethodChannel('navigation/lan');
  @override
  Future<String?> read() => _channel.invokeMethod<String>('readAddress');
  @override
  Future<void> write(String address) =>
      _channel.invokeMethod<void>('writeAddress', address);
  @override
  Future<String?> readPairingCode() =>
      _channel.invokeMethod<String>('readPairingCode');
  @override
  Future<void> writePairingCode(String? code) =>
      _channel.invokeMethod<void>('writePairingCode', code);
}

class LanDiscovery {
  LanDiscovery({
    @visibleForTesting Future<RawDatagramSocket> Function()? socketFactory,
    TlsPins? pins,
  }) : _pins = pins ?? TlsPins.instance,
       _socketFactory =
           socketFactory ??
           (() => RawDatagramSocket.bind(InternetAddress.anyIPv4, 0));
  final TlsPins _pins;
  final Future<RawDatagramSocket> Function() _socketFactory;
  Future<Uri?>? _finding;
  RawDatagramSocket? _socket;
  Completer<Uri?>? _pending;

  /// Broadcast queries are coalesced; a unicast query to [target] (an
  /// address typed by the user) always runs and accepts only its reply.
  Future<Uri?> find(String code, {InternetAddress? target}) => target != null
      ? _find(code, target)
      : _finding ??= _find(code, null).whenComplete(() => _finding = null);

  Future<Uri?> _find(String code, InternetAddress? target) async {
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
          if (packet == null ||
              packet.data.length > 512 ||
              done.isCompleted ||
              (target != null && packet.address != target)) {
            return;
          }
          try {
            final found = parseDiscoveryReply(
              jsonDecode(utf8.decode(packet.data)) as Map,
              nonce: nonce,
              host: packet.address.address,
              code: code,
              pins: _pins,
            );
            if (found != null) done.complete(found);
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
        target ?? InternetAddress('255.255.255.255'),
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
    TlsPins? pins,
    this.enabled = true,
    this.healthTimeout = const Duration(seconds: 3),
  }) : _pins = pins ?? TlsPins.instance,
       _client = (pins ?? TlsPins.instance).client(client);
  final TlsPins _pins;
  final LanAddressStore store;
  final LanDiscover discover;
  final void Function()? cancelDiscovery;
  final http.Client _client;
  final Duration healthTimeout;
  bool enabled;
  LanState state = LanState.offline;
  Uri? address;
  String? error;
  bool _disposed = false, _checking = false;
  bool _foreground = true;
  String? _savedAddress, _code;

  /// Address typed by the user: discovery asks it directly (unicast).
  Uri? _manual;
  (LanState, bool, Uri?, String?)? _published;
  int _epoch = 0, _failures = 0;
  Timer? _retry;
  Completer<void>? _abort;
  bool get _active => !_disposed && enabled && _foreground;
  bool get available => _active && state == LanState.connected;
  bool get paired => _code != null;
  String get label => switch (state) {
    LanState.unpaired => 'UNPAIRED · Введите код сопряжения с сервера',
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

  void _useCode(String? code) {
    _code = code;
    _pins.authToken = code == null ? null : lanAuthToken(code);
  }

  Future<void> start() async {
    final epoch = _epoch;
    try {
      _useCode(normalizePairingCode(await store.readPairingCode()));
    } catch (_) {
      /* No saved code: the user enters it in the LAN dialog. */
    }
    try {
      final saved = await store.read();
      if (_disposed || epoch != _epoch) return;
      if (saved != null) {
        final (savedAddress, pin) = decodeLanAddress(saved);
        address = savedAddress;
        _pins.pin(savedAddress.host, savedAddress.port, pin);
        _savedAddress = saved;
      }
    } catch (_) {
      /* Missing, legacy http or unpinned address: discover again. */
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

  /// Saves a new pairing [code] and/or connects to a typed [address].
  /// Both are validated first; throws [FormatException] with a Russian
  /// message and changes nothing when either is malformed.
  Future<void> configure({String? code, String? address}) async {
    if (_disposed) return;
    final normalized = code == null ? null : normalizePairingCode(code);
    if (code != null && normalized == null) {
      throw const FormatException(
        'Код сопряжения — 12 букв и цифр, например ABCD-EFGH-JKLM',
      );
    }
    final manual = address == null || address.trim().isEmpty
        ? null
        : parseLanAddress(address);
    if (normalized != null && normalized != _code) {
      await store.writePairingCode(normalized);
      _useCode(normalized);
      // Another code may mean another server: find it again.
      this.address = null;
      _failures = 0;
    }
    if (manual != null) {
      _manual = manual;
      this.address = null;
      _failures = 0;
    }
    ++_epoch;
    _abortCheck();
    cancelDiscovery?.call();
    error = null;
    _set(LanState.offline);
    // check() in progress schedules the new settings after cancellation.
    await check();
  }

  Future<void> connect(String value) => configure(address: value);

  Future<void> check() async {
    if (!_active || _checking) return;
    final code = _code;
    if (code == null) {
      _retry?.cancel();
      _set(LanState.unpaired);
      return;
    }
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
      var candidate = address;
      final pinned =
          candidate != null &&
          _pins.pinFor(candidate.host, candidate.port) != null;
      if (!pinned || _failures >= 2) {
        final target = _manual == null
            ? null
            : InternetAddress(_manual!.host, type: InternetAddressType.IPv4);
        candidate =
            await discover(code, target: target) ?? (pinned ? candidate : null);
      }
      if (!current()) return;
      if (candidate == null) {
        _failures++;
        if (_manual != null) {
          error =
              'Сервер ${_manual!.host} не ответил. Проверьте адрес, код '
              'сопряжения и что сервер запущен';
          _set(LanState.error);
        } else {
          _set(LanState.offline);
        }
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
        if (response.statusCode == 401) {
          throw const FormatException(
            'Код сопряжения не принят. Введите код, который показывает сервер',
          );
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
      final verified = address!;
      final pin = _pins.pinFor(verified.host, verified.port);
      if (pin == null) throw const HandshakeException('No certificate pin');
      try {
        final verifiedAddress = encodeLanAddress(verified, pin);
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
            (e is SocketException && e is! TlsException) ||
            e is TimeoutException ||
            e is http.ClientException;
        debugPrint('LAN check failed ($_failures): ${e.runtimeType}');
        // One missed check on a working connection is not a lost server: the
        // next one, 2 s later, decides.
        if (offline && state == LanState.connected && _failures == 1) return;
        error = offline
            ? null
            : e is HandshakeException || e is TlsException
            ? 'Сертификат сервера не совпадает. Телефон заново найдёт '
                  'сервер по коду сопряжения'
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
    if (!_active || _checking || _code == null) return;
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
