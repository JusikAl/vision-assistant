import 'dart:io';

import 'package:crypto/crypto.dart';
import 'package:http/http.dart' as http;
import 'package:http/io_client.dart';

/// Certificate pinning for the self-signed LAN server (see backend/tls_cert.py).
///
/// The server's certificate is never CA-valid, so every TLS handshake reaches
/// [verify]: it is accepted only if its SHA-256 equals the pinned fingerprint.
/// A host explicitly allowed for trust-on-first-use may present any
/// certificate once; its fingerprint is remembered so the caller can pin it
/// after the server proved itself (healthy `/health`).
class TlsPins {
  TlsPins();

  /// Shared by every LAN client (health checks, VLM, detection WebSocket).
  static final TlsPins instance = TlsPins();

  final Map<String, String> _pins = {};
  final Set<String> _trustOnFirstUse = {};
  final Map<String, String> _seen = {};

  static final _hex = RegExp(r'^[a-f0-9]{64}$');
  static String _id(String host, int port) => '$host:$port';

  static bool isFingerprint(String? value) =>
      value != null && _hex.hasMatch(value);

  static String fingerprintOf(List<int> der) => sha256.convert(der).toString();

  String? pinFor(String host, int port) => _pins[_id(host, port)];

  /// Fingerprint presented during a trust-on-first-use handshake.
  String? seenFor(String host, int port) => _seen[_id(host, port)];

  void pin(String host, int port, String fingerprint) {
    if (!isFingerprint(fingerprint)) {
      throw ArgumentError.value(fingerprint, 'fingerprint');
    }
    final id = _id(host, port);
    _pins[id] = fingerprint;
    _trustOnFirstUse.remove(id);
  }

  void allowTrustOnFirstUse(String host, int port) {
    final id = _id(host, port);
    if (!_pins.containsKey(id)) _trustOnFirstUse.add(id);
  }

  void forget(String host, int port) {
    final id = _id(host, port);
    _pins.remove(id);
    _trustOnFirstUse.remove(id);
    _seen.remove(id);
  }

  /// The decision used by [HttpClient.badCertificateCallback].
  bool verify(List<int> der, String host, int port) {
    final id = _id(host, port);
    final actual = fingerprintOf(der);
    final pinned = _pins[id];
    if (pinned != null) return actual == pinned;
    if (_trustOnFirstUse.contains(id)) {
      _seen[id] = actual;
      return true;
    }
    return false;
  }

  /// dart:io client for https/wss to pinned LAN servers. Plain http is
  /// unaffected (no certificate involved).
  HttpClient httpClient() => HttpClient()
    ..connectionTimeout = const Duration(seconds: 5)
    ..badCertificateCallback = (cert, host, port) =>
        verify(cert.der, host, port);

  http.Client client() => IOClient(httpClient());
}
