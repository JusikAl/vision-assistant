package kz.navisense.app

import android.os.Debug
import android.os.Process
import android.view.WindowManager
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodChannel

class MainActivity : FlutterActivity() {
    private var vosk: VoskBridge? = null
    private var beta: BetaBridge? = null
    private var lan: LanBridge? = null
    private var device: DeviceBridge? = null
    private var compass: CompassBridge? = null
    private var ocr: OcrBridge? = null
    private var testSession: TestSessionBridge? = null
    private var settings: SettingsBridge? = null
    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)
        vosk = VoskBridge(this, flutterEngine.dartExecutor.binaryMessenger)
        beta = BetaBridge(this, flutterEngine.dartExecutor.binaryMessenger)
        lan = LanBridge(this, flutterEngine.dartExecutor.binaryMessenger)
        device = DeviceBridge(this, flutterEngine.dartExecutor.binaryMessenger)
        compass = CompassBridge(this, flutterEngine.dartExecutor.binaryMessenger)
        ocr = OcrBridge(this, flutterEngine.dartExecutor.binaryMessenger)
        testSession = TestSessionBridge(this, flutterEngine.dartExecutor.binaryMessenger)
        settings = SettingsBridge(this, flutterEngine.dartExecutor.binaryMessenger)
        // Detection and route guidance keep the screen on: a screen timeout
        // pauses the app and would silence warnings (ScreenAwake in Dart).
        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, "navisense/screen")
            .setMethodCallHandler { call, result ->
                if (call.method != "keepOn") {
                    result.notImplemented()
                } else {
                    if (call.arguments == true) {
                        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
                    } else {
                        window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
                    }
                    result.success(null)
                }
            }
        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, "navigation/performance")
            .setMethodCallHandler { call, result ->
                if (call.method != "snapshot") {
                    result.notImplemented()
                } else {
                    // On-demand diagnostics only: no polling on the camera thread.
                    val runtime = Debug.getRuntimeStats()
                    // Optional local-plugin counters; absent with upstream CameraX.
                    val packing = runCatching {
                        Class.forName("io.flutter.plugins.camerax.ImageProxyUtilsProxyApi")
                            .getMethod("packingStats").invoke(null)
                    }.getOrNull()
                    result.success(mapOf(
                        "camera_packing" to packing,
                        "cpu_ms" to Process.getElapsedCpuTime(),
                        "java_allocated_bytes" to (runtime["art.gc.bytes-allocated"]?.toLongOrNull() ?: 0L),
                        "java_gc_count" to (runtime["art.gc.gc-count"]?.toLongOrNull() ?: 0L),
                        "java_gc_ms" to (runtime["art.gc.gc-time"]?.toLongOrNull() ?: 0L),
                        "native_heap_bytes" to Debug.getNativeHeapAllocatedSize(),
                        "pss_kb" to Debug.getPss()
                    ))
                }
            }
    }
    override fun onRequestPermissionsResult(requestCode: Int, permissions: Array<out String>, grantResults: IntArray) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        vosk?.onPermissionResult(requestCode, grantResults)
    }
    override fun onStop() {
        vosk?.cancel()
        super.onStop()
    }
    override fun cleanUpFlutterEngine(flutterEngine: FlutterEngine) {
        vosk?.close()
        vosk = null
        beta?.close(); beta = null
        lan?.close(); lan = null
        device?.close(); device = null
        compass?.close(); compass = null
        ocr?.close(); ocr = null
        testSession?.close(); testSession = null
        settings?.close(); settings = null
        super.cleanUpFlutterEngine(flutterEngine)
    }
}
