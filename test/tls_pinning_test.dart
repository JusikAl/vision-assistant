import 'dart:convert';
import 'dart:io' show HandshakeException;

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:yolo_live_detection/services/lan_connection_service.dart';
import 'package:yolo_live_detection/services/tls_pinning.dart';

class MemoryStore implements LanAddressStore {
  String? value;
  @override
  Future<String?> read() async => value;
  @override
  Future<void> write(String address) async => value = address;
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
const host = '192.168.1.5';
const port = 8000;

void main() {
  group('TlsPins', () {
    test('pinned host accepts only the pinned certificate', () {
      final pins = TlsPins()..pin(host, port, serverPin);
      expect(pins.verify(serverCert, host, port), isTrue);
      expect(pins.verify(attackerCert, host, port), isFalse);
      expect(pins.verify(serverCert, host, 9000), isFalse); // other port
    });

    test('unknown hosts are rejected; TOFU hosts are recorded', () {
      final pins = TlsPins();
      expect(pins.verify(serverCert, host, port), isFalse);
      pins.allowTrustOnFirstUse(host, port);
      expect(pins.verify(serverCert, host, port), isTrue);
      expect(pins.seenFor(host, port), serverPin);
      pins.pin(host, port, serverPin);
      expect(pins.verify(attackerCert, host, port), isFalse);
    });

    test('fingerprints are lower-case sha256 hex', () {
      expect(TlsPins.isFingerprint(serverPin), isTrue);
      expect(TlsPins.isFingerprint(serverPin.toUpperCase()), isFalse);
      expect(() => TlsPins().pin(host, port, 'abc'), throwsArgumentError);
    });
  });

  group('stored address', () {
    test('round-trips https with its pin', () {
      final uri = Uri.parse('https://$host:$port');
      final (address, pin) = decodeLanAddress(encodeLanAddress(uri, serverPin));
      expect(address, uri);
      expect(pin, serverPin);
    });

    test('legacy http entries and junk pins carry no pin', () {
      expect(decodeLanAddress('http://$host:$port').$2, isNull);
      expect(decodeLanAddress('https://$host:$port|not-a-pin').$2, isNull);
      expect(decodeLanAddress('http://$host:$port|$serverPin').$2, isNull);
    });
  });

  group('discovery reply', () {
    test('a TLS fingerprint switches to https and pins immediately', () {
      final pins = TlsPins();
      final found = parseDiscoveryReply(
        {
          'service': 'navi-vlm-v1',
          'nonce': 'n',
          'port': port,
          'tls_sha256': serverPin,
        },
        nonce: 'n',
        host: host,
        pins: pins,
      );
      expect(found.toString(), 'https://$host:$port');
      expect(pins.pinFor(host, port), serverPin);
    });

    test('legacy servers stay on http; wrong nonce is ignored', () {
      final pins = TlsPins();
      final reply = {'service': 'navi-vlm-v1', 'nonce': 'n', 'port': port};
      expect(
        parseDiscoveryReply(
          reply,
          nonce: 'n',
          host: host,
          pins: pins,
        ).toString(),
        'http://$host:$port',
      );
      expect(
        parseDiscoveryReply(reply, nonce: 'x', host: host, pins: pins),
        isNull,
      );
    });
  });

  group('LanConnectionService', () {
    test('manual https address is pinned on first verified use', () async {
      final pins = TlsPins();
      final store = MemoryStore();
      final service = LanConnectionService(
        store: store,
        pins: pins,
        discover: () async => null,
        client: MockClient((request) async {
          // Simulates the TLS handshake that dart:io performs.
          if (!pins.verify(serverCert, request.url.host, request.url.port)) {
            throw const HandshakeException('pin mismatch');
          }
          return health();
        }),
      );
      await service.connect('https://$host:$port');
      expect(service.available, isTrue);
      expect(pins.pinFor(host, port), serverPin);
      expect(store.value, 'https://$host:$port|$serverPin');
      service.dispose();
    });

    test('a changed certificate is refused with a clear message', () async {
      final pins = TlsPins();
      final store = MemoryStore()..value = 'https://$host:$port|$serverPin';
      final service = LanConnectionService(
        store: store,
        pins: pins,
        discover: () async => null,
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
