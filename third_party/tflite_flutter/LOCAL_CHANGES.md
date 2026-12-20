# Local tflite_flutter 0.12.1 changes

Upstream Apache-2.0 license retained. Three files differ from pub.dev 0.12.1:
`lib/src/delegates/xnnpack_delegate.dart`, `lib/src/delegates/gpu_delegate.dart`
and `lib/src/bindings/bindings.dart`.

- On Android the app links LiteRT 1.4.0, whose `TfLiteXNNPackDelegateOptions`
  is 56 bytes on arm64, while the generated binding struct is 24 bytes. Passing
  the old struct made native code read past the allocation (memory corruption,
  random crashes when the XNNPack delegate is enabled).
- The fork allocates a struct matching the LiteRT 1.4 header and fills it with
  `TfLiteXNNPackDelegateOptionsDefault()` before setting `numThreads`.
  Other platforms keep the upstream path.
- `GpuDelegateOptionsV2.liteRtDefaults` starts from the library's own default
  options and can ask for OpenCL only.
- `TFLITE_C_LIBRARY` in the environment names the C library for tests on a
  computer (`test/yolo_real_engine_test.dart`). Not read on Android and iOS.

Remove this override only when upstream ships bindings for LiteRT >= 1.4
(check `xnnpack_delegate.h` of the linked LiteRT version).
