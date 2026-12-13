import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:fake_async/fake_async.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:navisense/services/lan_connection_service.dart';
import 'package:navisense/services/tls_pinning.dart';
import 'package:navisense/services/vlm_service.dart';

class MemoryStore implements LanAddressStore {
  MemoryStore({this.value, this.code = 'ABCDEFGHJKLM'});
  String? value, code;
  final writes = <String>[];
  @override
  Future<String?> read() async => value;
  @override
  Future<void> write(String address) async {
    value = address;
    writes.add(address);
  }

  @override
  Future<String?> readPairingCode() async => code;
  @override
  Future<void> writePairingCode(String? value) async => code = value;
}

final pin = 'ab' * 32;

/// Discovery that found [found] with a signed reply, so its pin is known.
LanDiscover discoverAt(Uri found) => (code, {target}) async {
  TlsPins.instance.pin(found.host, found.port, pin);
  return found;
};

http.Response health({bool available = true}) => http.Response(
  jsonEncode({
    'status': 'ok',
    'vlm_available': available,
    'model': 'qwen3-vl:2b-instruct',
  }),
  200,
);

void main() {
  final address = Uri.parse('https://192.168.1.5:8000');
  test('stable health avoids repeated persistence and UI notifications', () {
    fakeAsync((time) {
      final store = MemoryStore();
      var notifications = 0, probes = 0;
      final service = LanConnectionService(
        store: store,
        discover: discoverAt(address),
        client: MockClient((r) async {
          probes++;
          return health();
        }),
      );
      service.addListener(() => notifications++);
      unawaited(service.start());
      time.flushMicrotasks();
      final initialNotifications = notifications;
      for (var i = 0; i < 100; i++) {
        unawaited(service.check());
        time.flushMicrotasks();
      }
      expect(probes, 101);
      expect(store.writes, hasLength(1));
      expect(notifications, initialNotifications);
      expect(time.nonPeriodicTimerCount, 1);
      service.dispose();
      expect(time.nonPeriodicTimerCount, 0);
    });
  });
  test('background stops health timers and resumes with one probe', () {
    fakeAsync((time) {
      var probes = 0;
      final service = LanConnectionService(
        store: MemoryStore(),
        discover: discoverAt(address),
        client: MockClient((r) async {
          probes++;
          return health();
        }),
      );
      unawaited(service.start());
      time.flushMicrotasks();
      service.setForeground(false);
      time.elapse(const Duration(minutes: 10));
      time.flushMicrotasks();
      expect(probes, 1);
      expect(service.available, isFalse);
      expect(time.nonPeriodicTimerCount, 0);
      service.setForeground(true);
      time.flushMicrotasks();
      expect(probes, 2);
      expect(service.available, isTrue);
      expect(time.nonPeriodicTimerCount, 1);
      service.dispose();
    });
  });
  test('repeated transport failures respect capped backoff instead of storming health', () {
    fakeAsync((time) {
      var probes = 0;
      final service = LanConnectionService(
        store: MemoryStore(),
        discover: discoverAt(address),
        client: MockClient((r) async {
          probes++;
          return health();
        }),
      );
      unawaited(service.start());
      time.flushMicrotasks();
      for (var i = 0; i < 20; i++) {
        service.reportFailure();
      }
      time.flushMicrotasks();
      expect(probes, 1);
      time.elapse(const Duration(seconds: 59));
      expect(probes, 1);
      time.elapse(const Duration(seconds: 1));
      time.flushMicrotasks();
      expect(probes, 2);
      expect(service.available, isTrue);
      service.dispose();
    });
  });
  test(
    'discovery coalesces calls and closes a socket bound after cancellation',
    () async {
      final bound = Completer<RawDatagramSocket>();
      var binds = 0;
      final discovery = LanDiscovery(
        socketFactory: () {
          binds++;
          return bound.future;
        },
      );
      final first = discovery.find('ABCDEFGHJKLM');
      final second = discovery.find('ABCDEFGHJKLM');
      expect(identical(first, second), isTrue);
      discovery.cancel();
      final socket = await RawDatagramSocket.bind(
        InternetAddress.loopbackIPv4,
        0,
      );
      bound.complete(socket);
      expect(await first, isNull);
      expect(await second, isNull);
      expect(binds, 1);
      expect(socket.send([1], InternetAddress.loopbackIPv4, 9), 0);
    },
  );
  test('private LAN parsing rejects public, loopback, emulator, credentials and paths', () {
    expect(parseLanAddress('192.168.1.5').toString(), address.toString());
    expect(parseLanAddress('172.16.0.5:8123').port, 8123);
    expect(
      parseLanAddress('https://192.168.1.5:8443').toString(),
      'https://192.168.1.5:8443',
    );
    for (final input in [
      'http://192.168.1.5:8000',
      'localhost:8000',
      '127.0.0.1:8000',
      '10.0.2.2:8000',
      '8.8.8.8:8000',
      'ftp://192.168.1.5',
      'https://8.8.8.8',
      'http://user@192.168.1.5',
      '192.168.1.5:8000/vlm',
      '192.168.1.5:99999',
      'bad address',
      '192.168.1.5?x=1',
    ]) {
      expect(
        () => parseLanAddress(input),
        throwsFormatException,
        reason: input,
      );
    }
  });

  test(
    'discovered FastAPI connects and verified address survives restart',
    () async {
      final store = MemoryStore();
      final first = LanConnectionService(
        store: store,
        discover: discoverAt(address),
        client: MockClient((r) async {
          expect(r.url.path, '/health');
          return health();
        }),
      );
      await first.start();
      expect(first.available, isTrue);
      expect(store.value, '$address|$pin');
      first.dispose();
      final second = LanConnectionService(
        store: store,
        discover: (_, {target}) async =>
            throw StateError('Saved address must be tried first'),
        client: MockClient((r) async => health()),
      );
      await second.start();
      expect(second.address, address);
      expect(second.available, isTrue);
      second.dispose();
    },
  );

  test(
    'reachable FastAPI with missing VLM is distinguished from offline',
    () async {
      final service = LanConnectionService(
        store: MemoryStore(),
        discover: discoverAt(address),
        client: MockClient((r) async => health(available: false)),
      );
      await service.start();
      expect(service.state, LanState.vlmUnavailable);
      expect(service.available, isFalse);
      service.dispose();
    },
  );

  test('startup without server has bounded exponential retries and recovers after Wi-Fi loss', () {
    fakeAsync((time) {
      var online = false, probes = 0;
      final service = LanConnectionService(
        store: MemoryStore(),
        discover: discoverAt(address),
        client: MockClient((r) async {
          probes++;
          if (!online) throw const SocketException('Wi-Fi lost');
          return health();
        }),
      );
      unawaited(service.start());
      time.flushMicrotasks();
      expect(service.state, LanState.offline);
      expect(probes, 1);
      time.elapse(const Duration(seconds: 2));
      time.flushMicrotasks();
      expect(probes, 2);
      time.elapse(const Duration(seconds: 3));
      expect(probes, 2);
      online = true;
      time.elapse(const Duration(seconds: 1));
      time.flushMicrotasks();
      expect(service.available, isTrue);
      expect(probes, 3);
      online = false;
      time.elapse(const Duration(seconds: 15));
      time.flushMicrotasks();
      expect(service.state, LanState.connected); // one miss
      time.elapse(const Duration(seconds: 2));
      time.flushMicrotasks();
      expect(service.state, LanState.offline);
      service.dispose();
      expect(time.nonPeriodicTimerCount + time.periodicTimerCount, 0);
    });
  });

  test(
    'OFFLINE_ONLY sends no HTTP, discovery, VLM or cancel requests',
    () async {
      final client = MockClient(
        (r) async => throw StateError('Network forbidden'),
      );
      final service = LanConnectionService(
        store: MemoryStore(),
        enabled: false,
        discover: (_, {target}) async =>
            throw StateError('Discovery forbidden'),
        client: client,
      );
      await service.start();
      await service.check();
      await service.connect(address.toString());
      expect(service.state, LanState.offline);
      final backend = HttpVlmBackend.configured(
        () => address,
        client: client,
        canRequest: () => false,
      );
      final vlm = VlmService(
        backend: backend,
        canRequest: () => false,
        capture: () async => throw StateError('No capture in offline mode'),
        speak: (_, _, _) async {},
        cancelSpeech: (_) {},
      );
      expect(await vlm.describe(), isNull);
      await backend.cancel('old');
      vlm.dispose();
      service.dispose();
    },
  );

  test('incorrect IP is rejected without HTTP or persistence', () async {
    final store = MemoryStore();
    final service = LanConnectionService(
      store: store,
      discover: (_, {target}) async => null,
      client: MockClient((r) async => throw StateError('No HTTP')),
    );
    await expectLater(service.connect('8.8.8.8:8000'), throwsFormatException);
    expect(store.writes, isEmpty);
    service.dispose();
  });

  test('unreachable manual IP is asked directly and not persisted', () async {
    final store = MemoryStore();
    final asked = <String?>[];
    final service = LanConnectionService(
      store: store,
      discover: (_, {target}) async {
        asked.add(target?.address);
        return null;
      },
      client: MockClient((r) async => throw StateError('No pinned server')),
    );
    await service.start();
    expect(asked, [null], reason: 'broadcast first');
    asked.clear();
    await service.connect('192.168.1.99:8000');
    expect(asked, ['192.168.1.99']);
    expect(service.state, LanState.error);
    expect(service.error, contains('192.168.1.99'));
    expect(store.writes, isEmpty);
    service.dispose();
  });

  test('without a pairing code nothing is sent and no timer runs', () {
    fakeAsync((time) {
      final store = MemoryStore(code: null);
      final service = LanConnectionService(
        store: store,
        discover: (_, {target}) async => throw StateError('No discovery'),
        client: MockClient((r) async => throw StateError('No HTTP')),
      );
      unawaited(service.start());
      time.flushMicrotasks();
      expect(service.state, LanState.unpaired);
      expect(service.label, contains('код сопряжения'));
      expect(time.nonPeriodicTimerCount, 0);
      service.dispose();
    });
  });

  test('a typed code is checked, saved normalized and used', () async {
    final store = MemoryStore(code: null);
    final codes = <String>[];
    final service = LanConnectionService(
      store: store,
      discover: (code, {target}) async {
        codes.add(code);
        return discoverAt(address)(code);
      },
      client: MockClient((r) async => health()),
    );
    await service.start();
    await expectLater(service.configure(code: 'ABC'), throwsFormatException);
    expect(store.code, isNull);
    await service.configure(code: 'hjkl-mnpq-rstu');
    expect(store.code, 'HJKLMNPQRSTU');
    expect(codes, ['HJKLMNPQRSTU']);
    expect(service.available, isTrue);
    service.dispose();
  });

  test('a rejected token asks for the pairing code', () async {
    final service = LanConnectionService(
      store: MemoryStore(),
      discover: discoverAt(address),
      client: MockClient(
        (r) async => http.Response('{"detail":"Pairing code required"}', 401),
      ),
    );
    await service.start();
    expect(service.state, LanState.error);
    expect(service.error, contains('Код сопряжения не принят'));
    service.dispose();
  });

  test('parallel checks are coalesced and response after offline switch is ignored', () async {
    final gate = Completer<http.Response>();
    var probes = 0;
    final store = MemoryStore();
    final service = LanConnectionService(
      store: store,
      discover: discoverAt(address),
      client: MockClient((r) {
        probes++;
        return gate.future;
      }),
    );
    final pending = service.start();
    await Future<void>.delayed(Duration.zero);
    await service.check();
    expect(probes, 1);
    service.setEnabled(false);
    gate.complete(health());
    await pending;
    expect(service.state, LanState.offline);
    expect(store.writes, isEmpty);
    service.dispose();
  });

  test('health timeout releases one probe and backs off', () {
    fakeAsync((time) {
      var probes = 0;
      final service = LanConnectionService(
        store: MemoryStore(),
        discover: discoverAt(address),
        client: MockClient((r) {
          probes++;
          return Completer<http.Response>().future;
        }),
      );
      unawaited(service.start());
      time.flushMicrotasks();
      time.elapse(const Duration(seconds: 3));
      time.flushMicrotasks();
      expect(service.state, LanState.offline);
      expect(probes, 1);
      time.elapse(const Duration(seconds: 2));
      time.flushMicrotasks();
      expect(probes, 2);
      service.dispose();
    });
  });

  test(
    'wrong health contract produces ERROR and never persists address',
    () async {
      final store = MemoryStore();
      final service = LanConnectionService(
        store: store,
        discover: discoverAt(address),
        client: MockClient((r) async => http.Response('{"status":"ok"}', 200)),
      );
      await service.start();
      expect(service.state, LanState.error);
      expect(store.writes, isEmpty);
      service.dispose();
    },
  );

  test('one missed check keeps the connection, the second one ends it', () {
    fakeAsync((time) {
      var failing = 0;
      final service = LanConnectionService(
        store: MemoryStore(),
        discover: discoverAt(address),
        client: MockClient((r) async {
          if (failing > 0) {
            failing--;
            throw const SocketException('Wi-Fi hiccup');
          }
          return health();
        }),
      );
      final states = <LanState>[];
      unawaited(service.start());
      time.flushMicrotasks();
      expect(service.available, isTrue);
      service.addListener(() => states.add(service.state));

      failing = 1;
      time.elapse(const Duration(seconds: 20));
      expect(failing, 0);
      expect(service.available, isTrue);
      expect(states, isEmpty);

      failing = 2;
      time.elapse(const Duration(seconds: 15));
      time.elapse(const Duration(seconds: 2));
      expect(states.first, LanState.offline);
      time.elapse(const Duration(seconds: 10));
      expect(service.available, isTrue);
      service.dispose();
    });
  });
  test('changed saved IP is rediscovered after two failures', () {
    fakeAsync((time) {
      final store = MemoryStore(value: 'https://192.168.1.99:8000|$pin');
      final service = LanConnectionService(
        store: store,
        discover: discoverAt(address),
        client: MockClient((r) async {
          if (r.url.host.endsWith('.99')) {
            throw const SocketException('Old address');
          }
          return health();
        }),
      );
      unawaited(service.start());
      time.flushMicrotasks();
      time.elapse(const Duration(seconds: 6));
      time.flushMicrotasks();
      expect(service.address, address);
      expect(service.available, isTrue);
      expect(store.value, '$address|$pin');
      service.dispose();
    });
  });

  test('VLM transport refuses redirects outside selected LAN', () async {
    final backend = HttpVlmBackend(
      address,
      client: MockClient((r) async {
        expect(r.followRedirects, isFalse);
        return http.Response('', 302, headers: {'location': 'http://8.8.8.8'});
      }),
    );
    await expectLater(
      backend.describe(
        VlmFrame(Uint8List.fromList([255, 216]), DateTime.now()),
        'redirect',
        Completer<void>().future,
      ),
      throwsStateError,
    );
    backend.dispose();
  });
}
