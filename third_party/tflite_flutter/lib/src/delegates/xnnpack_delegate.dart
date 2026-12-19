/*
 * Copyright 2023 The TensorFlow Authors. All Rights Reserved.
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *             http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */
import 'dart:ffi';
import 'dart:io';

import 'package:ffi/ffi.dart';
import 'package:quiver/check.dart';
import 'package:tflite_flutter/src/bindings/bindings.dart';
import 'package:tflite_flutter/src/bindings/tensorflow_lite_bindings_generated.dart';

import '../delegate.dart';

/// XNNPack Delegate
class XNNPackDelegate implements Delegate {
  Pointer<TfLiteDelegate> _delegate;
  bool _deleted = false;

  @override
  Pointer<TfLiteDelegate> get base => _delegate;

  XNNPackDelegate._(this._delegate);

  factory XNNPackDelegate({XNNPackDelegateOptions? options}) {
    if (options == null) {
      return XNNPackDelegate._(
        tfliteBinding.TfLiteXNNPackDelegateCreate(nullptr),
      );
    }
    return XNNPackDelegate._(
        tfliteBinding.TfLiteXNNPackDelegateCreate(options.base));
  }

  @override
  void delete() {
    checkState(!_deleted, message: 'XNNPackDelegate already deleted.');
    tfliteBinding.TfLiteXNNPackDelegateDelete(_delegate);
    _deleted = true;
  }
}

/// XNNPackDelegate Options
class XNNPackDelegateOptions {
  Pointer<TfLiteXNNPackDelegateOptions> _options;
  bool _deleted = false;

  Pointer<TfLiteXNNPackDelegateOptions> get base => _options;

  XNNPackDelegateOptions._(this._options);

  /// [extraFlags] are OR-ed into the runtime's default flags, for example
  /// TFLITE_XNNPACK_DELEGATE_FLAG_FORCE_FP16 (0x4).
  factory XNNPackDelegateOptions({
    int numThreads = 1,
    int extraFlags = 0,
  }) {
    if (Platform.isAndroid) {
      // Android is pinned to com.google.ai.edge.litert:litert:1.4.0.
      // Its ABI is 56 bytes on arm64, while the old generated struct is 24.
      // Passing the old struct lets native code read beyond the allocation.
      // Header: google-ai-edge/LiteRT v1.4.0
      // tflite/delegates/xnnpack/xnnpack_delegate.h
      final options = calloc<_AndroidLiteRt14XnnpackOptions>();
      options.ref = _androidXnnpackDefaults();
      options.ref.numThreads = numThreads;
      options.ref.flags |= extraFlags;
      return XNNPackDelegateOptions._(options.cast());
    }
    final options = calloc<TfLiteXNNPackDelegateOptions>();
    options.ref.num_threads = numThreads;
    options.ref.flags |= extraFlags;

    return XNNPackDelegateOptions._(options);
  }

  void delete() {
    checkState(!_deleted, message: 'XNNPackDelegate already deleted.');
    calloc.free(_options);
    _deleted = true;
  }
}

// Keep the Android ABI separate so older iOS/desktop runtimes are unaffected.
final class _AndroidLiteRt14XnnpackOptions extends Struct {
  @Int32()
  external int numThreads;
  @Uint32()
  external int runtimeFlags;
  @Uint32()
  external int flags;
  external Pointer<Void> weightsCache;
  @Bool()
  external bool handleVariableOps;
  external Pointer<Char> weightCacheFilePath;
  @Int32()
  external int weightCacheFileDescriptor;
  external Pointer<Void> weightCacheProvider;
}

final _AndroidLiteRt14XnnpackOptions Function() _androidXnnpackDefaults =
    DynamicLibrary.open('libtensorflowlite_jni.so').lookupFunction<
        _AndroidLiteRt14XnnpackOptions Function(),
        _AndroidLiteRt14XnnpackOptions Function()>(
  'TfLiteXNNPackDelegateOptionsDefault',
);
