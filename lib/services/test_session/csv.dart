import 'dart:async';
import 'dart:io';

/// One CSV line (RFC 4180): null is an empty cell; text with a comma, quote
/// or line break is quoted. Doubles are written as given, so round first.
String csvLine(Iterable<Object?> cells) => cells
    .map((cell) {
      if (cell == null) return '';
      final text = cell is bool ? (cell ? '1' : '0') : '$cell';
      return text.contains(RegExp('[",\r\n]'))
          ? '"${text.replaceAll('"', '""')}"'
          : text;
    })
    .join(',');

/// Append-only CSV file: UTF-8, header on the first line.
///
/// Rows go to memory first and are written in the background, so a slow
/// storage never holds up a detection result. (An [IOSink] would do, but it
/// refuses new rows while it is being flushed.)
class CsvFile {
  CsvFile(this.file, this.header)
    : _out = file.openSync(mode: FileMode.append) {
    _buffer.writeln(csvLine(header));
    _kick();
  }

  final File file;
  final List<String> header;
  final RandomAccessFile _out;
  final StringBuffer _buffer = StringBuffer();
  Future<void>? _writing;
  bool _closed = false;
  int rows = 0;

  /// The first write failure (a full disk); later rows are dropped.
  String? error;

  void add(List<Object?> cells) {
    assert(
      cells.length == header.length,
      '${file.path}: ${cells.length} cells',
    );
    if (_closed || error != null) return;
    _buffer.writeln(csvLine(cells));
    rows++;
    _kick();
  }

  void _kick() => _writing ??= _drain().whenComplete(() {
    _writing = null;
    // A row added between the last write and this callback.
    if (_buffer.isNotEmpty && error == null) _kick();
  });

  Future<void> _drain() async {
    try {
      while (_buffer.isNotEmpty) {
        final text = _buffer.toString();
        _buffer.clear();
        await _out.writeString(text);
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

  Future<void> close() async {
    if (_closed) return;
    _closed = true;
    await flush();
    try {
      await _out.close();
    } catch (e) {
      error ??= '$e';
    }
  }
}
