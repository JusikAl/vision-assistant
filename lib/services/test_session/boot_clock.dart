import 'dart:ffi';
import 'dart:io';

/// The one time scale of the field-test files: milliseconds since boot,
/// the same counter as Android's `SystemClock.elapsedRealtime()`
/// (`CLOCK_BOOTTIME`). Kotlin stamps the wake word and the end of a command
/// with `elapsedRealtime`, so Dart has to read the same clock and not a
/// [Stopwatch], which starts at zero and stops while the phone sleeps.
///
/// Off Android (tests, desktop) it falls back to a stopwatch.
class BootClock {
  BootClock() : _fake = null;
  BootClock.fake(int Function() read) : _fake = read;

  final int Function()? _fake;

  /// Set up by the first reading: nothing native runs while the mode is off.
  late final int Function()? _read = _fake ?? _android();
  final Stopwatch _fallback = Stopwatch()..start();

  int nowMs() => _read?.call() ?? _fallback.elapsedMilliseconds;

  static const _clockBoottime = 7; // linux/time.h

  static int Function()? _android() {
    if (!Platform.isAndroid) return null;
    try {
      final libc = DynamicLibrary.open('libc.so');
      final gettime = libc
          .lookupFunction<
            Int32 Function(Int32, Pointer<Int64>),
            int Function(int, Pointer<Int64>)
          >('clock_gettime');
      final calloc = libc
          .lookupFunction<
            Pointer<Int64> Function(Size, Size),
            Pointer<Int64> Function(int, int)
          >('calloc');
      // struct timespec on arm64: two 64-bit fields. One buffer for the
      // lifetime of the app: the clock is read from the main isolate only.
      final spec = calloc(2, 8);
      if (spec == nullptr || gettime(_clockBoottime, spec) != 0) return null;
      return () {
        gettime(_clockBoottime, spec);
        return spec[0] * 1000 + spec[1] ~/ 1000000;
      };
    } catch (_) {
      return null;
    }
  }
}
