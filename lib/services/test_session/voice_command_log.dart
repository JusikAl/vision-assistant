import 'dart:async';
import 'dart:io';

import 'csv.dart';

/// How a row of voice_commands.csv began.
enum VoiceTrigger {
  /// The wake word fired.
  wake,

  /// The microphone button.
  button,

  /// The tester pressed «Не сработало»: the wake word was said, the app did
  /// not react. The app cannot know this itself.
  missed,
}

/// One row of voice_commands.csv. Times are [BootClock] milliseconds.
class VoiceCommandRow {
  VoiceCommandRow(
    this.log,
    this.id,
    this.trigger, {
    required this.createdMs,
    this.wallMs,
  });
  final VoiceCommandLog log;
  final int id;
  final VoiceTrigger trigger;
  final int createdMs;
  final int? wallMs;

  int? wakeMs, cmdEndMs, requestSentMs, firstSentenceMs;
  int? speechStartMs, speechEndMs;

  /// Vosk's final result (after the 0.9 s of silence that ends a phrase).
  int? finalMs;

  /// Start of «Смотрю, подождите» and the like, spoken before the request.
  int? ackStartMs;
  double? wakeScore;
  String recognizedText = '', matchedCommand = '', source = 'none';
  String error = '', saidText = '';
  bool? correct;

  /// «Я не звал»: the wake word fired on something else.
  bool falseWake = false;

  bool get marked => correct != null || falseWake;

  static const header = [
    'id',
    't_wake_ms',
    't_cmd_end_ms',
    'recognized_text',
    'matched_command',
    'source',
    't_request_sent_ms',
    't_first_sentence_ms',
    't_speech_start_ms',
    't_speech_end_ms',
    'error',
    'said_text',
    'correct',
    // Beyond the requested columns.
    'trigger',
    'false_wake',
    't_final_ms',
    't_ack_start_ms',
    't_row_ms',
    'wall_ms',
    'wake_score',
  ];

  List<Object?> get cells => [
    id,
    wakeMs,
    cmdEndMs,
    recognizedText,
    matchedCommand,
    source,
    requestSentMs,
    firstSentenceMs,
    speechStartMs,
    speechEndMs,
    error,
    saidText,
    correct,
    trigger.name,
    falseWake,
    finalMs,
    ackStartMs,
    createdMs,
    wallMs,
    wakeScore?.toStringAsFixed(3),
  ];
}

/// voice_commands.csv. The tester marks a row after the command, so the
/// small file is rewritten as a whole on every change, through a temporary
/// file: a crash leaves the previous complete version.
class VoiceCommandLog {
  VoiceCommandLog(this.file);
  final File file;
  final List<VoiceCommandRow> rows = [];
  Future<void>? _writing;
  bool _dirty = false;
  String? error;

  VoiceCommandRow add(
    VoiceTrigger trigger, {
    required int createdMs,
    int? wallMs,
  }) {
    final row = VoiceCommandRow(
      this,
      rows.length + 1,
      trigger,
      createdMs: createdMs,
      wallMs: wallMs,
    );
    rows.add(row);
    return row;
  }

  String get text => [
    VoiceCommandRow.header,
    for (final row in rows) row.cells,
  ].map((cells) => '${csvLine(cells)}\n').join();

  void save() {
    _dirty = true;
    _writing ??= _write().whenComplete(() {
      _writing = null;
      if (_dirty) save();
    });
  }

  Future<void> _write() async {
    try {
      while (_dirty) {
        _dirty = false;
        final temporary = File('${file.path}.tmp');
        await temporary.writeAsString(text, flush: true);
        await temporary.rename(file.path);
      }
    } catch (e) {
      error = '$e';
    }
  }

  Future<void> flush() async {
    while (_writing != null) {
      await _writing;
    }
  }
}
