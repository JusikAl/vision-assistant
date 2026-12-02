# Local tflite_flutter 0.12.1 changes

Upstream Apache-2.0 license retained. Only one file differs from pub.dev 0.12.1:
`lib/src/delegates/xnnpack_delegate.dart`.

- On Android the app links LiteRT 1.4.0, whose `TfLiteXNNPackDelegateOptions`
  is 56 bytes on arm64, while the generated binding struct is 24 bytes. Passing
  the old struct made native code read past the allocation (memory corruption,
  random crashes when the XNNPack delegate is enabled).
- The fork allocates a struct matching the LiteRT 1.4 header and fills it with
  `TfLiteXNNPackDelegateOptionsDefault()` before setting `numThreads`.
  Other platforms keep the upstream path.

Remove this override only when upstream ships bindings for LiteRT >= 1.4
(check `xnnpack_delegate.h` of the linked LiteRT version).
