import 'dart:convert';
import 'dart:io';

import 'package:crypto/crypto.dart';
import 'package:http/http.dart' as http;
import 'package:http/io_client.dart';

/// Certificate pins and the pairing token for the self-signed LAN server
/// (see backend/tls_cert.py and backend/pairing.py).
///
/// The server's certificate is never CA-valid, so every TLS handshake reaches
/// [verify]: it is accepted only if its SHA-256 equals the pinned fingerprint.
/// Pins come only from discovery replies signed with the pairing code (or
/// from storage after such a reply), never from trust-on-first-use.
class TlsPins {
  TlsPins();

  /// Shared by every LAN client (health checks, VLM, detection WebSocket).
  static final TlsPins instance = TlsPins();

  final Map<String, String> _pins = {};

  /// `X-Navi-Token` for the paired server, from [lanAuthToken].
  String? authToken;

  static final _hex = RegExp(r'^[a-f0-9]{64}$');
  static String _id(String host, int port) => '$host:$port';

  static bool isFingerprint(String? value) =>
      value != null && _hex.hasMatch(value);

  static String fingerprintOf(List<int> der) => sha256.convert(der).toString();

  String? pinFor(String host, int port) => _pins[_id(host, port)];

  void pin(String host, int port, String fingerprint) {
    if (!isFingerprint(fingerprint)) {
      throw ArgumentError.value(fingerprint, 'fingerprint');
    }
    _pins[_id(host, port)] = fingerprint;
  }

  void forget(String host, int port) => _pins.remove(_id(host, port));

  /// The decision used by [HttpClient.badCertificateCallback].
  bool verify(List<int> der, String host, int port) {
    final pinned = _pins[_id(host, port)];
    return pinned != null && fingerprintOf(der) == pinned;
  }

  /// The token goes only to a pinned https/wss server, never elsewhere.
  Map<String, String> headersFor(Uri url) {
    final token = authToken;
    final secure = url.scheme == 'https' || url.scheme == 'wss';
    if (token == null || !secure || pinFor(url.host, url.port) == null) {
      return const {};
    }
    return {'X-Navi-Token': token};
  }

  /// dart:io client for https/wss to pinned LAN servers.
  HttpClient httpClient() => HttpClient()
    ..connectionTimeout = const Duration(seconds: 5)
    ..badCertificateCallback = (cert, host, port) =>
        verify(cert.der, host, port);

  /// http client that verifies pins and adds the pairing token.
  /// [inner] replaces the dart:io transport in tests.
  http.Client client([http.Client? inner]) =>
      _PairedClient(inner ?? IOClient(httpClient()), this);
}

class _PairedClient extends http.BaseClient {
  _PairedClient(this._inner, this._pins);
  final http.Client _inner;
  final TlsPins _pins;

  @override
  Future<http.StreamedResponse> send(http.BaseRequest request) {
    request.headers.addAll(_pins.headersFor(request.url));
    return _inner.send(request);
  }

  @override
  void close() => _inner.close();
}

// ======================================
// PAIRING (same as backend/pairing.py)
// ======================================

/// No 0/O and 1/I: the code is read from the laptop and typed on the phone.
const pairingAlphabet = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789';

/// 12 characters (60 bits): see backend/pairing.py.
const pairingCodeLength = 12;
final _pairingCode = RegExp('^[$pairingAlphabet]{$pairingCodeLength}\$');

/// "abcd-efgh-jklm " -> "ABCDEFGHJKLM"; null when it is not a pairing code.
String? normalizePairingCode(String? input) {
  if (input == null) return null;
  final code = input.replaceAll(RegExp(r'[\s-]'), '').toUpperCase();
  return _pairingCode.hasMatch(code) ? code : null;
}

String _mac(String code, String message) =>
    Hmac(sha256, ascii.encode(code)).convert(ascii.encode(message)).toString();

String lanAuthToken(String code) => _mac(code, 'navi-lan-auth-v1');

String discoverySignature(
  String code,
  String nonce,
  int port,
  String tlsSha256,
) => _mac(code, 'navi-discovery-v1|$nonce|$port|$tlsSha256');
