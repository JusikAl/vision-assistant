import 'package:flutter/foundation.dart';

import '../cloud_access.dart';

/// The user's own 2GIS API key: with it the phone asks 2GIS directly and the
/// project website is not needed for places and routes.
///
/// The key is typed in «Облачные функции» and stays on the phone. It is never
/// built into the APK: anyone can read it there, and 2GIS ties a key to an
/// application only for its own mobile SDK, not for HTTP requests.
class DgisAccess extends ChangeNotifier {
  DgisAccess({CloudTokenStore? store})
    : _store = store ?? PlatformCloudTokenStore.dgis();

  static final DgisAccess instance = DgisAccess();

  final CloudTokenStore _store;
  String? _key;
  Future<void>? _loading;

  bool get configured => _key != null;

  /// For the request only; never log it or a URL that contains it.
  String? get key => _key;

  /// "1a2b…" for the settings dialog; never the whole key.
  String? get keyHint => _key == null ? null : '${_key!.substring(0, 4)}…';

  /// Reads the saved key once; later calls reuse the same future.
  Future<void> load() => _loading ??= _load();

  Future<void> _load() async {
    String? saved;
    try {
      saved = await _store.read();
    } catch (_) {
      saved = null; // No native side (tests, desktop).
    }
    _key = saved != null && isDgisKey(saved) ? saved : null;
    notifyListeners();
  }

  /// Saves the key; null or "" removes it.
  /// Throws [FormatException] with a Russian message on a malformed key.
  Future<void> setKey(String? input) async {
    final key = input?.trim() ?? '';
    if (key.isNotEmpty && !isDgisKey(key)) {
      throw const FormatException(invalidKey);
    }
    await load(); // A slower first read must not undo this.
    await _store.write(key.isEmpty ? null : key);
    _key = key.isEmpty ? null : key;
    notifyListeners();
  }

  static const invalidKey =
      'Это не ключ 2ГИС. Скопируйте его целиком из личного кабинета 2ГИС.';

  /// 2GIS does not document the format: the keys seen are UUIDs and, in older
  /// accounts, ten letters and digits. Only obvious mistakes are refused, such
  /// as a website device key or text with spaces. Same rule in LanBridge.kt.
  static bool isDgisKey(String value) =>
      RegExp(r'^(?!navi_|sk-)[A-Za-z0-9-]{8,80}$').hasMatch(value);
}
