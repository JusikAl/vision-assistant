import 'dart:async';
import 'dart:convert';

import 'package:flutter/foundation.dart';
import 'package:http/http.dart' as http;

import '../../core/safety_config.dart';
import '../cloud_access.dart';
import '../navigation/geo.dart';
import '../navigation/location_source.dart';
import '../navigation/route_guide.dart' show LocationFix;

/// One map object that marks a zone: a crossing node, a road line, a stop,
/// a building entrance. Geometry follows GeoJSON order: [lon, lat].
@immutable
class ZoneFeature {
  const ZoneFeature(this.zone, this.points, {this.source = ''});
  final GeoZone zone;

  /// One point for a node, two or more for a line.
  final List<LatLng> points;
  final String source;

  static ZoneFeature? fromJson(Object? raw) {
    if (raw is! Map) return null;
    final zone = GeoZone.parse(raw['zone']);
    final geometry = raw['geometry'];
    if (zone == GeoZone.other || geometry is! Map) return null;
    LatLng? point(Object? pair) {
      if (pair is! List || pair.length < 2) return null;
      final lon = pair[0], lat = pair[1];
      if (lon is! num || lat is! num || !lon.isFinite || !lat.isFinite) {
        return null;
      }
      if (lat.abs() > 90 || lon.abs() > 180) return null;
      return LatLng(lat.toDouble(), lon.toDouble());
    }

    final coordinates = geometry['coordinates'];
    final points = switch (geometry['type']) {
      'Point' => [point(coordinates)].nonNulls.toList(),
      'LineString' when coordinates is List =>
        coordinates.take(500).map(point).nonNulls.toList(),
      _ => const <LatLng>[],
    };
    if (points.isEmpty) return null;
    return ZoneFeature(
      zone,
      List.unmodifiable(points),
      source: '${raw['source'] ?? ''}',
    );
  }

  double distanceTo(LatLng p) => points.length == 1
      ? distanceMeters(p, points.first)
      : distanceToPolyline(p, points);
}

/// Zone at one GPS position: the highest-priority zone that has a feature
/// within [GeoConfig.radiusM] (crossing > roadway > stop > entrance > other).
/// tool/geo_replay.py implements the same rule.
({GeoZone zone, double? distanceM}) classifyZone(
  LatLng position,
  Iterable<ZoneFeature> features,
  GeoConfig config,
) {
  final nearest = <GeoZone, double>{};
  for (final feature in features) {
    final d = feature.distanceTo(position);
    if (d <= config.radiusM && d < (nearest[feature.zone] ?? double.infinity)) {
      nearest[feature.zone] = d;
    }
  }
  for (final zone in config.zonePriority) {
    final d = nearest[zone];
    if (d != null) return (zone: zone, distanceM: d);
  }
  return (zone: GeoZone.other, distanceM: null);
}

/// Why the zone is what it is; anything but [map] means "other".
enum ZoneReason { map, noGps, gpsStale, gpsInaccurate, noData, dataStale, off }

@immutable
class ZoneEstimate {
  const ZoneEstimate({
    required this.zone,
    required this.reason,
    this.position,
    this.accuracyM,
    this.fixAgeMs,
    this.dataAgeMs,
    this.distanceM,
  });
  static const off = ZoneEstimate(zone: GeoZone.other, reason: ZoneReason.off);

  final GeoZone zone;
  final ZoneReason reason;
  final LatLng? position;
  final double? accuracyM, distanceM;
  final int? fixAgeMs, dataAgeMs;

  Map<String, Object?> toJson() => {
    'zone': zone.name,
    'zone_reason': reason.name,
    'lat': position?.lat,
    'lon': position?.lon,
    'gps_accuracy_m': accuracyM,
    'gps_age_ms': fixAgeMs,
    'zone_data_age_ms': dataAgeMs,
    'zone_distance_m': distanceM == null
        ? null
        : double.parse(distanceM!.toStringAsFixed(1)),
  };
}

/// Map objects around a point, as the website's /api/mobile/v1/zones/
/// returns them (2GIS stops and entrances, OpenStreetMap roads and crossings).
abstract interface class ZoneFetcher {
  Future<Map<String, dynamic>> fetch(LatLng center, double radiusM);
}

class CloudZoneFetcher implements ZoneFetcher {
  CloudZoneFetcher({http.Client? client, CloudAccess? access})
    : _http = client ?? http.Client(),
      _access = access ?? CloudAccess.instance;
  final http.Client _http;
  final CloudAccess _access;

  @override
  Future<Map<String, dynamic>> fetch(LatLng center, double radiusM) async {
    await _access.load();
    if (!_access.configured) throw StateError('cloud key not configured');
    final response = await _http
        .post(
          _access.endpoint('zones/'),
          headers: {
            ..._access.headers,
            'Content-Type': 'application/json; charset=utf-8',
          },
          body: jsonEncode({
            'lat': center.lat,
            'lon': center.lon,
            'radius': radiusM.round(),
          }),
        )
        .timeout(const Duration(seconds: 8));
    if (response.statusCode != 200) {
      throw StateError('zones HTTP ${response.statusCode}');
    }
    final data = jsonDecode(utf8.decode(response.bodyBytes));
    if (data is! Map<String, dynamic>) throw const FormatException('zones');
    return data;
  }

  void close() => _http.close();
}

/// Keeps the zone around the user up to date for the geo-adaptive
/// threshold. Map objects are fetched every [GeoConfig.queryInterval] or
/// after a move of [GeoConfig.queryMoveM], for a radius a little larger than
/// [GeoConfig.radiusM], and the zone is recomputed for every fix. Without
/// GPS, network or fresh data the zone is [GeoZone.other] (uniform
/// threshold): the offline safety loop never depends on the network.
class GeoZoneService {
  GeoZoneService({
    required this.location,
    required this.fetcher,
    SafetyConfig? config,
    DateTime Function()? clock,
    this.onResponse,
  }) : _config = config ?? SafetyConfig.current,
       _clock = clock ?? DateTime.now;

  final LocationSource location;
  final ZoneFetcher fetcher;
  final SafetyConfig _config;
  final DateTime Function() _clock;

  /// Every map response (or error) with the query position, for the
  /// experiment log: replaying a video must see the same zones.
  final void Function(Map<String, Object?> record)? onResponse;

  StreamSubscription<LocationFix>? _fixes;
  Timer? _timer;
  LocationFix? _fix;
  DateTime? _fixAt, _queriedAt, _dataAt;
  LatLng? _queriedFrom;
  List<ZoneFeature> _features = const [];
  bool _inFlight = false, _running = false;
  String? lastError;

  GeoConfig get _geo => _config.geo;
  bool get running => _running;

  Future<void> start() async {
    if (_running) return;
    _running = true;
    _timer = Timer.periodic(const Duration(seconds: 1), (_) => _maybeQuery());
    try {
      onFix(await location.current());
    } catch (error) {
      lastError = '$error';
    }
    if (!_running) return;
    _fixes = location.fixes().listen(
      onFix,
      onError: (Object error) => lastError = '$error',
    );
  }

  Future<void> stop() async {
    _running = false;
    _timer?.cancel();
    _timer = null;
    await _fixes?.cancel();
    _fixes = null;
  }

  @visibleForTesting
  void onFix(LocationFix fix) {
    if (!_running) return;
    _fix = fix;
    _fixAt = _clock();
    _maybeQuery();
  }

  void _maybeQuery() {
    final fix = _fix, fixAt = _fixAt;
    if (!_running || _inFlight || fix == null || fixAt == null) return;
    final now = _clock();
    if (now.difference(fixAt) > _geo.maxFixAge) return;
    final last = _queriedAt, lastPosition = _queriedFrom;
    final due =
        last == null ||
        now.difference(last) >= _geo.queryInterval ||
        (lastPosition != null &&
            distanceMeters(lastPosition, fix.position) > _geo.queryMoveM);
    if (!due) return;
    unawaited(_query(fix, now));
  }

  Future<void> _query(LocationFix fix, DateTime at) async {
    _inFlight = true;
    _queriedAt = at;
    _queriedFrom = fix.position;
    final radius = _geo.radiusM + _geo.fetchMarginM;
    final record = <String, Object?>{
      'query_lat': fix.position.lat,
      'query_lon': fix.position.lon,
      'query_accuracy_m': fix.accuracy,
      'radius_m': radius,
    };
    try {
      final data = await fetcher.fetch(fix.position, radius);
      final raw = data['features'];
      final features = raw is List
          ? raw.take(2000).map(ZoneFeature.fromJson).nonNulls.toList()
          : <ZoneFeature>[];
      if (!_running) return;
      _features = List.unmodifiable(features);
      _dataAt = _clock();
      lastError = null;
      onResponse?.call({...record, 'ok': true, 'response': data});
    } catch (error) {
      lastError = '$error';
      onResponse?.call({...record, 'ok': false, 'error': '$error'});
    } finally {
      _inFlight = false;
    }
  }

  /// Zone for the current moment. Cheap: called once per detection result.
  ZoneEstimate estimate() {
    if (!_running) return ZoneEstimate.off;
    final now = _clock();
    final fix = _fix, fixAt = _fixAt, dataAt = _dataAt;
    if (fix == null || fixAt == null) {
      return const ZoneEstimate(zone: GeoZone.other, reason: ZoneReason.noGps);
    }
    final fixAge = now.difference(fixAt).inMilliseconds;
    final dataAge = dataAt == null
        ? null
        : now.difference(dataAt).inMilliseconds;
    ZoneEstimate other(ZoneReason reason) => ZoneEstimate(
      zone: GeoZone.other,
      reason: reason,
      position: fix.position,
      accuracyM: fix.accuracy,
      fixAgeMs: fixAge,
      dataAgeMs: dataAge,
    );
    if (fixAge > _geo.maxFixAge.inMilliseconds) {
      return other(ZoneReason.gpsStale);
    }
    if (!fix.accuracy.isFinite || fix.accuracy > _geo.maxGpsAccuracyM) {
      return other(ZoneReason.gpsInaccurate);
    }
    if (dataAge == null) return other(ZoneReason.noData);
    if (dataAge > _geo.maxDataAge.inMilliseconds) {
      return other(ZoneReason.dataStale);
    }
    final result = classifyZone(fix.position, _features, _geo);
    return ZoneEstimate(
      zone: result.zone,
      reason: ZoneReason.map,
      position: fix.position,
      accuracyM: fix.accuracy,
      fixAgeMs: fixAge,
      dataAgeMs: dataAge,
      distanceM: result.distanceM,
    );
  }
}
