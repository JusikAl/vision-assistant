import 'dart:convert';
import 'dart:math' as math;

import 'package:flutter/services.dart' show AssetBundle;

import '../geo_context/geo_zone_service.dart';
import '../navigation/geo.dart';

/// Zones from the OpenStreetMap rectangle bundled with the app, for field
/// tests without the website: same answer shape as [CloudZoneFetcher], no
/// network. Used only in the test mode and only without a cloud key.
///
/// The file is made by tool/make_test_map.py with the website's own zone
/// rules (web/mobile_api/zones.py).
class SavedMapZones implements ZoneFetcher {
  SavedMapZones(this._bundle, {this.asset = assetPath});
  static const assetPath = 'assets/test_map/zones.json';
  static const outside = 'outside the saved map area';

  final AssetBundle _bundle;
  final String asset;
  Future<_SavedMap>? _map;

  Future<_SavedMap> _load() async =>
      _SavedMap(jsonDecode(await _bundle.loadString(asset, cache: false)));

  @override
  Future<Map<String, dynamic>> fetch(LatLng center, double radiusM) async {
    final map = await (_map ??= _load());
    // Outside the rectangle there is no data: an error ages the last answer
    // out ("dataStale"), instead of a false "nothing around".
    if (!map.contains(center, radiusM)) {
      throw StateError(outside);
    }
    return {
      'type': 'FeatureCollection',
      'features': [
        for (final (raw, feature) in map.features)
          if (feature.distanceTo(center) <= radiusM) raw,
      ],
      'sources': {
        'osm': {'ok': true, 'count': map.features.length},
        '2gis': {'ok': false, 'error': 'not_used'},
      },
      'osm_base': map.osmBase,
      'center': {'lat': center.lat, 'lon': center.lon},
      'radius_m': radiusM,
      'cached': true,
    };
  }
}

class _SavedMap {
  _SavedMap(Object? json)
    : bbox = [
        for (final v in (json as Map)['bbox'] as List) (v as num).toDouble(),
      ],
      osmBase = json['osm_base'] as String?,
      features = [
        for (final raw in json['features'] as List)
          if (ZoneFeature.fromJson(raw) case final feature?)
            (raw as Object, feature),
      ];

  /// South, west, north, east.
  final List<double> bbox;
  final String? osmBase;
  final List<(Object, ZoneFeature)> features;

  /// The whole circle is inside: near the edge an object across it would
  /// be missing without notice.
  bool contains(LatLng p, double radiusM) {
    final dLat = radiusM / 110540;
    final dLon = radiusM / (111320 * math.cos(p.lat * math.pi / 180));
    return p.lat - dLat >= bbox[0] &&
        p.lon - dLon >= bbox[1] &&
        p.lat + dLat <= bbox[2] &&
        p.lon + dLon <= bbox[3];
  }
}
