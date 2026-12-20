import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';

/// Cloud features (scene description by Claude, 2GIS places and walking
/// routes) go through the project website. The Claude and 2GIS keys stay on
/// that server; the app holds only a revocable per-device key that the user
/// creates in the website profile («Ключи приложения»). Places and routes also
/// work without the website, with the user's own 2GIS key (DgisAccess).
///
/// The website address is set at build time:
/// `--dart-define=NAVI_CLOUD_URL=https://example.org/`. Without it the cloud
/// features are off and the LAN server and text reading on the phone still work.
class CloudAccess extends ChangeNotifier {
  CloudAccess({
    String baseUrl = const String.fromEnvironment('NAVI_CLOUD_URL'),
    CloudTokenStore? store,
  }) : baseUrl = parseCloudUrl(baseUrl),
       _store = store ?? PlatformCloudTokenStore();

  static final CloudAccess instance = CloudAccess();

  /// Website root (https, ends with "/"), or null when the build has none.
  final Uri? baseUrl;
  final CloudTokenStore _store;
  String? _token;
  Future<void>? _loading;

  /// The build knows the website, so a device key can be entered.
  bool get available => baseUrl != null;

  /// A device key is saved: cloud requests can be sent.
  bool get configured => baseUrl != null && _token != null;

  /// "navi_AbCd…" for the settings dialog; never the whole key.
  String? get keyHint => _token == null ? null : '${_token!.substring(0, 9)}…';

  Map<String, String> get headers => {
    if (_token != null) 'Authorization': 'Bearer $_token',
  };

  Uri endpoint(String path) => baseUrl!.resolve('api/mobile/v1/$path');

  /// Reads the saved key once; later calls reuse the same future.
  Future<void> load() => _loading ??= _load();

  Future<void> _load() async {
    try {
      final saved = await _store.read();
      _token = saved != null && isDeviceKey(saved) ? saved : null;
    } catch (_) {
      _token = null; // No native side (tests, desktop): cloud stays off.
    }
    notifyListeners();
  }

  /// Saves a key from the website profile; null or "" removes it.
  /// Throws [FormatException] with a Russian message on a malformed key.
  Future<void> setKey(String? input) async {
    final key = input?.trim() ?? '';
    if (key.isNotEmpty && !isDeviceKey(key)) {
      throw const FormatException(
        'Это не ключ устройства. Он начинается с navi_ и выдаётся в профиле на сайте.',
      );
    }
    await _store.write(key.isEmpty ? null : key);
    _token = key.isEmpty ? null : key;
    notifyListeners();
  }

  static bool isDeviceKey(String value) =>
      RegExp(r'^navi_[A-Za-z0-9_-]{20,90}$').hasMatch(value);
}

/// Only https without credentials, query or fragment; null when unusable.
Uri? parseCloudUrl(String input) {
  final text = input.trim();
  if (text.isEmpty) return null;
  final uri = Uri.tryParse(text);
  if (uri == null ||
      uri.scheme != 'https' ||
      uri.host.isEmpty ||
      uri.userInfo.isNotEmpty ||
      uri.hasQuery ||
      uri.hasFragment) {
    debugPrint('NAVI_CLOUD_URL ignored: it must be an https:// address');
    return null;
  }
  return uri.replace(path: uri.path.endsWith('/') ? uri.path : '${uri.path}/');
}

abstract interface class CloudTokenStore {
  Future<String?> read();
  Future<void> write(String? key);
}

/// Android SharedPreferences "cloud" (app-private, backups disabled).
class PlatformCloudTokenStore implements CloudTokenStore {
  PlatformCloudTokenStore()
    : _readMethod = 'readCloudToken',
      _writeMethod = 'writeCloudToken';

  /// The user's own 2GIS key, see DgisAccess.
  PlatformCloudTokenStore.dgis()
    : _readMethod = 'readDgisKey',
      _writeMethod = 'writeDgisKey';

  static const _channel = MethodChannel('navigation/lan');
  final String _readMethod, _writeMethod;
  @override
  Future<String?> read() => _channel.invokeMethod<String>(_readMethod);
  @override
  Future<void> write(String? key) =>
      _channel.invokeMethod<void>(_writeMethod, key);
}

@visibleForTesting
class MemoryCloudTokenStore implements CloudTokenStore {
  MemoryCloudTokenStore([this.value]);
  String? value;
  @override
  Future<String?> read() async => value;
  @override
  Future<void> write(String? key) async => value = key;
}
