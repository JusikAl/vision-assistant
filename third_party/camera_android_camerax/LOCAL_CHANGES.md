# Local CameraX 0.7.6 changes

Upstream BSD license retained. Runtime dependencies unchanged.

- NV21 API accepts ImageProxy directly, skipping getPlanes/Pigeon plane buffer
  serialization. Return the newly packed byte array without copying it again.
- Tight output allocation (width*height*3/2) for padded Y rows. Duplicate source
  ByteBuffers to preserve their positions; no output byte arrays reused while
  codec delivery is in flight.
- Optional frameAdmission callback runs before fetching any plane bytes. Dropped
  proxies are closed immediately; accepted proxies close in finally on errors.
- Optional frameSampling callback names the columns and rows the listener needs;
  ImageProxyUtils.samplePlanes then reads only those pixels (luma, then V and U)
  and the frame carries the raw format sampledFrameFormat. Null: whole frame.
- Optional frameProfile callback measures conversion/channel duration and bytes.
- Optional analysis dimensions apply to ImageAnalysis only; Preview/ImageCapture
  retain the controller preset. Defaults preserve the upstream resolution.
- createCameraWithSettings without fps clears the frame rate of the previous
  camera; upstream keeps it.
- ProcessCameraProvider.getInstance answers nothing once the engine is detached;
  upstream throws IllegalArgumentException and the process dies when the app is
  closed while the camera starts.
- Pigeon schema and both generated bindings changed together. Regeneration with
  upstream Pigeon 27.3.2 must preserve the ImageProxy argument.

The application supplies admission/profiling callbacks only for its page lifetime.
Do not edit global Pub cache copies: pubspec overrides this local package.
