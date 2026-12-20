import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:navisense/services/cloud_access.dart';
import 'package:navisense/services/navigation/dgis_access.dart';

/// Made-up keys in the two shapes 2GIS gives out.
const uuidKey = '01234567-89ab-cdef-0123-456789abcdef';
const shortKey = 'abcdef1234';

class _BrokenStore implements CloudTokenStore {
  @override
  Future<String?> read() async => throw StateError('no native side');
  @override
  Future<void> write(String? key) async => throw StateError('disk full');
}

void main() {
  test('both known key shapes pass, other keys and text do not', () {
    expect(DgisAccess.isDgisKey(uuidKey), isTrue);
    expect(DgisAccess.isDgisKey(shortKey), isTrue);
    for (final wrong in [
      '',
      'abc',
      'navi_abcdefghijklmnopqrstuvwxyz012345',
      'sk-ant-api03-abcdef',
      'мой ключ 2гис',
      '$uuidKey&q=x',
      'key=$uuidKey',
      'a' * 81,
    ]) {
      expect(DgisAccess.isDgisKey(wrong), isFalse, reason: wrong);
    }
  });

  test('Android checks the key by the same rule', () {
    final rule = RegExp(r"RegExp\(r'(.+)'\)\.hasMatch").firstMatch(
      File('lib/services/navigation/dgis_access.dart').readAsStringSync(),
    )![1];
    final kotlin = RegExp(r'DGIS_KEY = Regex\("(.+)"\)').firstMatch(
      File('android/app/src/main/kotlin/kz/navisense/app/LanBridge.kt')
          .readAsStringSync(),
    )![1];
    expect(kotlin, rule);
  });

  test('a key is saved, hinted, loaded again and removed', () async {
    final store = MemoryCloudTokenStore();
    final access = DgisAccess(store: store);
    var notified = 0;
    access.addListener(() => notified++);
    await access.load();
    expect(access.configured, isFalse);
    expect(access.keyHint, isNull);

    await access.setKey('  $uuidKey ');
    expect(store.value, uuidKey);
    expect(access.key, uuidKey);
    expect(access.keyHint, '0123…', reason: 'never the whole key');
    expect(notified, greaterThan(1));

    final restarted = DgisAccess(store: store);
    await restarted.load();
    expect(restarted.key, uuidKey);
    await restarted.setKey('');
    expect(store.value, isNull);
    expect(restarted.configured, isFalse);
  });

  test('a malformed key is refused and the saved one stays', () async {
    final store = MemoryCloudTokenStore(uuidKey);
    final access = DgisAccess(store: store);
    await expectLater(
      access.setKey('не ключ'),
      throwsA(isA<FormatException>()),
    );
    await access.load();
    expect(access.key, uuidKey);
  });

  test(
    'a broken store means no key; a failed save is not shown as saved',
    () async {
      final access = DgisAccess(store: _BrokenStore());
      await access.load();
      expect(access.configured, isFalse);
      await expectLater(access.setKey(uuidKey), throwsStateError);
      expect(access.configured, isFalse);
    },
  );
}
