import 'dart:convert';
import 'dart:io' show HandshakeException, InternetAddress;

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:navisense/services/lan_connection_service.dart';
import 'package:navisense/services/tls_pinning.dart';

class MemoryStore implements LanAddressStore {
  MemoryStore({this.value, this.code = 'ABCDEFGH'});
  String? value, code;
  @override
  Future<String?> read() async => value;
  @override
  Future<void> write(String address) async => value = address;
  @override
  Future<String?> readPairingCode() async => code;
  @override
  Future<void> writePairingCode(String? value) async => code = value;
}

http.Response health() => http.Response(
  jsonEncode({
    'status': 'ok',
    'vlm_available': true,
    'model': 'qwen3-vl:2b-instruct',
  }),
  200,
);

final serverCert = utf8.encode('server certificate DER');
final attackerCert = utf8.encode('attacker certificate DER');
final serverPin = TlsPins.fingerprintOf(serverCert);
final attackerPin = TlsPins.fingerprintOf(attackerCert);
const host = '192.168.1.5';
const port = 8000;
const code = 'ABCDEFGH';

Map<String, Object> signedReply({
  String nonce = 'n',
  String pin = '',
  String signedWith = code,
}) {
  final tls = pin.isEmpty ? serverPin : pin;
  return {
    'service': 'navi-vlm-v2',
    'nonce': nonce,
    'port': port,
    'tls_sha256': tls,
    'auth': discoverySignature(signedWith, nonce, port, tls),
  };
}

void main() {
  group('TlsPins', () {
    test('pinned host accepts only the pinned certificate', () {
      final pins = TlsPins()..pin(host, port, serverPin);
      expect(pins.verify(serverCert, host, port), isTrue);
      expect(pins.verify(attackerCert, host, port), isFalse);
      expect(pins.verify(serverCert, host, 9000), isFalse); // other port
    });

    test('unknown hosts are rejected: no trust on first use', () {
      final pins = TlsPins();
      expect(pins.verify(serverCert, host, port), isFalse);
      pins
        ..pin(host, port, serverPin)
        ..forget(host, port);
      expect(pins.verify(serverCert, host, port), isFalse);
    });

    test('fingerprints are lower-case sha256 hex', () {
      expect(TlsPins.isFingerprint(serverPin), isTrue);
      expect(TlsPins.isFingerprint(serverPin.toUpperCase()), isFalse);
      expect(() => TlsPins().pin(host, port, 'abc'), throwsArgumentError);
    });

    test('the pairing token goes only to the pinned https server', () async {
      final pins = TlsPins()
        ..pin(host, port, serverPin)
        ..authToken = lanAuthToken(code);
      final seen = <String, String?>{};
      final client = pins.client(
        MockClient((request) async {
          seen[request.url.toString()] = request.headers['X-Navi-Token'];
          return http.Response('', 200);
        }),
      );
      await client.get(Uri.parse('https://$host:$port/health'));
      await client.get(Uri.parse('https://192.168.1.6:$port/health'));
      await client.get(Uri.parse('http://$host:$port/health'));
      expect(seen, {
        'https://$host:$port/health': lanAuthToken(code),
        'https://192.168.1.6:$port/health': null,
        'http://$host:$port/health': null,
      });
      expect(pins.headersFor(Uri.parse('wss://$host:$port/ws/detect')), {
        'X-Navi-Token': lanAuthToken(code),
      });
    });
  });

  group('pairing', () {
    test('codes are normalized like the server does', () {
      expect(normalizePairingCode(' abcd-efgh '), code);
      expect(normalizePairingCode('ABCD-EFG0'), isNull); // no 0/O
      expect(normalizePairingCode('ABCDEFG'), isNull);
      expect(normalizePairingCode(null), isNull);
    });

    test('HMAC values match backend/pairing.py', () {
      // python -c "import pairing; print(pairing.auth_token('ABCDEFGH'))"
      expect(
        lanAuthToken(code),
        '8691be3f7981d1145da02b443056a937ad20c851fc3776389afd93f215e28572',
      );
      expect(
        discoverySignature(code, 'a' * 32, 8123, 'ab' * 32),
        'cdfb520a9a9e62f6efc06aab0c39fc882a7414b0f1b4167dc83f06a42938520b',
      );
    });
  });

  group('stored address', () {
    test('round-trips https with its pin', () {
      final uri = Uri.parse('https://$host:$port');
      final (address, pin) = decodeLanAddress(encodeLanAddress(uri, serverPin));
      expect(address, uri);
      expect(pin, serverPin);
    });

    test('legacy http entries and entries without a pin are dropped', () {
      for (final saved in [
        'http://$host:$port',
        'https://$host:$port',
        'https://$host:$port|not-a-pin',
        'http://$host:$port|$serverPin',
      ]) {
        expect(() => decodeLanAddress(saved), throwsFormatException);
      }
    });
  });

  group('discovery reply', () {
    test('a reply signed with the pairing code is pinned at once', () {
      final pins = TlsPins();
      final found = parseDiscoveryReply(
        signedReply(),
        nonce: 'n',
        host: host,
        code: code,
        pins: pins,
      );
      expect(found.toString(), 'https://$host:$port');
      expect(pins.pinFor(host, port), serverPin);
    });

    test('unsigned, wrongly signed, stale or TLS-less replies are ignored', () {
      final pins = TlsPins();
      final unsigned = Map.of(signedReply())..remove('auth');
      final noTls = Map.of(signedReply())..remove('tls_sha256');
      final legacy = Map.of(signedReply())..['service'] = 'navi-vlm-v1';
      for (final reply in [
        unsigned,
        noTls,
        legacy,
        // Another machine on the Wi-Fi without the code signs its own pin.
        signedReply(pin: attackerPin, signedWith: 'HJKLMNPQ'),
        // A signature for one certificate does not cover another.
        {...signedReply(), 'tls_sha256': attackerPin},
      ]) {
        expect(
          parseDiscoveryReply(
            reply,
            nonce: 'n',
            host: host,
            code: code,
            pins: pins,
          ),
          isNull,
          reason: '$reply',
        );
      }
      expect(
        parseDiscoveryReply(
          signedReply(),
          nonce: 'x',
          host: host,
          code: code,
          pins: pins,
        ),
        isNull,
      );
      expect(pins.pinFor(host, port), isNull);
    });
  });

  group('LanConnectionService', () {
    test('a typed address is asked directly and pinned from its signed '
        'reply', () async {
      final pins = TlsPins();
      final store = MemoryStore();
      InternetAddress? asked;
      final service = LanConnectionService(
        store: store,
        pins: pins,
        discover: (code, {target}) async {
          asked = target;
          return parseDiscoveryReply(
            signedReply(),
            nonce: 'n',
            host: host,
            code: code,
            pins: pins,
          );
        },
        client: MockClient((request) async {
          // Simulates the TLS handshake that dart:io performs.
          if (!pins.verify(serverCert, request.url.host, request.url.port)) {
            throw const HandshakeException('pin mismatch');
          }
          expect(request.headers['X-Navi-Token'], lanAuthToken(code));
          return health();
        }),
      );
      await service.start();
      await service.connect('$host:$port');
      expect(asked?.address, host);
      expect(service.available, isTrue);
      expect(pins.pinFor(host, port), serverPin);
      expect(store.value, 'https://$host:$port|$serverPin');
      service.dispose();
    });

    test('a changed certificate is refused with a clear message', () async {
      final pins = TlsPins();
      final store = MemoryStore(value: 'https://$host:$port|$serverPin');
      final service = LanConnectionService(
        store: store,
        pins: pins,
        discover: (_, {target}) async => null,
        client: MockClient((request) async {
          if (!pins.verify(attackerCert, request.url.host, request.url.port)) {
            throw const HandshakeException('pin mismatch');
          }
          return health();
        }),
      );
      await service.start();
      expect(pins.pinFor(host, port), serverPin); // restored from storage
      expect(service.available, isFalse);
      expect(service.state, LanState.error);
      expect(service.error, contains('Сертификат'));
      expect(store.value, 'https://$host:$port|$serverPin'); // pin unchanged
      service.dispose();
    });
  });
}
