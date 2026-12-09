import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:navisense/services/cloud_access.dart';
import 'package:navisense/services/cloud_vlm_backend.dart';
import 'package:navisense/services/safety_service.dart';
import 'package:navisense/services/vlm_service.dart';

void main() {
  final never = Completer<void>().future;
  final now = DateTime.utc(2026, 12, 7);

  group('ObjectHint.summarize', () {
    test('groups pairs, objects ahead first, drops unknown input', () {
      final hints = ObjectHint.summarize([
        ('car', 'left'),
        ('person', 'center'),
        ('person', 'center'),
        ('road', 'center'), // scene context, not a warning class
        ('rocket', 'left'),
        ('chair', 'up'),
        ('traffic barrel', 'right'),
      ]);
      expect(hints.map((h) => h.wire), [
        'person:center:2',
        'car:left:1',
        'traffic barrel:right:1',
      ]);
      expect(hints.first.spoken, 'человек впереди (2)');
      expect(hints[1].spoken, 'автомобиль слева');
    });

    test('at most eight hints and counts up to nine', () {
      final many = [
        for (final name in SafetyService.ruleClasses)
          for (var i = 0; i < 12; i++) (name, 'right'),
      ];
      final hints = ObjectHint.summarize(many);
      expect(hints, hasLength(ObjectHint.maxHints));
      expect(hints.every((h) => h.count == 9), isTrue);
    });
  });

  group('LAN question', () {
    test('empty without objects; within the server limit when full', () {
      expect(ObjectHint.questionSuffix(const []), isEmpty);
      final longest = SafetyService.ruleClasses.toList()
        ..sort((a, b) => b.length.compareTo(a.length));
      final hints = [for (final name in longest) ObjectHint(name, 'right', 9)];
      final question =
          VlmTask.describe.question + ObjectHint.questionSuffix(hints);
      expect(question.length, lessThanOrEqualTo(500));
      expect(
        question,
        contains('Детектор препятствий на телефоне уверенно видит: '),
      );
      expect(question, contains('только если сам видишь'));
    });

    test('describe sends the list in the question, reading does not', () async {
      final questions = <String>[];
      final backend = HttpVlmBackend(
        Uri.parse('https://192.168.1.2:8000'),
        client: MockClient((request) async {
          final body = latin1.decode(request.bodyBytes);
          // Non-ASCII fields carry their own part headers (charset).
          final match = RegExp(
            'name="question"\r\n(?:[^\r\n]+\r\n)*\r\n([^\r]*)\r\n',
          ).firstMatch(body);
          questions.add(utf8.decode(latin1.encode(match!.group(1)!)));
          return http.Response('{}', 200);
        }),
      );
      const hints = [ObjectHint('person', 'center', 1)];
      for (final task in [VlmTask.describe, VlmTask.read]) {
        await backend.describe(
          VlmFrame(Uint8List(2), now, task: task, objects: hints),
          'id',
          never,
        );
      }
      expect(questions.first, startsWith(VlmTask.describe.question));
      expect(questions.first, contains('человек впереди.'));
      expect(questions.last, VlmTask.read.question);
    });
  });

  test('the website gets the wire form for descriptions only', () async {
    final access = CloudAccess(
      baseUrl: 'https://navi.example/',
      store: MemoryCloudTokenStore('navi_abcdefghijklmnopqrstuvwxyz012345'),
    );
    await access.load();
    final bodies = <String>[];
    final backend = CloudVlmBackend(
      access,
      client: MockClient((request) async {
        bodies.add(latin1.decode(request.bodyBytes));
        return http.Response.bytes(
          utf8.encode(jsonEncode({'description': 'На снимке стул.'})),
          200,
        );
      }),
    );
    const hints = [
      ObjectHint('person', 'center', 2),
      ObjectHint('electrical pole', 'left', 1),
    ];
    for (final task in [VlmTask.describe, VlmTask.bus]) {
      await backend.describe(
        VlmFrame(Uint8List(2), now, task: task, objects: hints),
        'id',
        never,
      );
    }
    expect(
      bodies.first,
      contains(
        'name="objects"\r\n\r\nperson:center:2,electrical pole:left:1\r\n',
      ),
    );
    expect(bodies.last, isNot(contains('name="objects"')));
    await backend.describe(VlmFrame(Uint8List(2), now), 'id', never);
    expect(bodies.last, isNot(contains('name="objects"')));
  });

  test('only confirmed objects of the latest result are reported', () {
    var clock = now;
    final safety = SafetyService(clock: () => clock);
    List<(String, String)> frame(List<Map<String, Object>> objects) {
      safety.evaluate(detections: objects, imageWidth: 100, imageHeight: 100);
      clock = clock.add(const Duration(milliseconds: 300));
      return safety.confirmedObjects();
    }

    Map<String, Object> box(String name, double x) => {
      'class_name': name,
      'confidence': .9,
      'bbox': [x, 30.0, x + 20, 80.0],
    };
    expect(frame([box('Person', 40)]), isEmpty); // not confirmed yet
    expect(frame([box('Person', 40), box('Car', 1)]), [('person', 'center')]);
    expect(frame([box('Car', 1)]), [('car', 'left')]); // person: no box now
  });

  test('the website accepts exactly the app warning classes', () {
    final source = File('web/mobile_api/claude.py').readAsStringSync();
    final dict = RegExp(
      r'OBJECT_NAMES = \{(.*?)\n\}',
      dotAll: true,
    ).firstMatch(source)!.group(1)!;
    final keys = RegExp(r'"([a-z ]+)":')
        .allMatches(dict)
        .map((m) => m.group(1))
        .toSet();
    expect(keys, SafetyService.ruleClasses.toSet());
  });
}
