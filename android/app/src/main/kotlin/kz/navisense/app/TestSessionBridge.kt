package kz.navisense.app

import android.app.Activity
import android.content.ClipData
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.ImageFormat
import android.graphics.Rect
import android.graphics.YuvImage
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.os.Process
import android.view.PixelCopy
import android.view.SurfaceView
import android.view.View
import android.view.ViewGroup
import androidx.core.content.FileProvider
import io.flutter.plugin.common.BinaryMessenger
import io.flutter.plugin.common.MethodChannel
import java.io.File
import java.util.concurrent.Executors
import java.util.zip.Deflater
import java.util.zip.ZipEntry
import java.util.zip.ZipOutputStream

/**
 * Field-test mode (lib/services/test_session): session folders in the app's
 * own external storage, frame pictures, screenshots and export. Nothing here
 * runs while the mode is off. Files leave the phone only through the system
 * Share sheet, opened by a button.
 */
class TestSessionBridge(private val activity: Activity, messenger: BinaryMessenger) : AutoCloseable {
    private val channel = MethodChannel(messenger, "navisense/test_session")
    private val preferences = activity.getSharedPreferences("test_mode", Activity.MODE_PRIVATE)
    private val main = Handler(Looper.getMainLooper())
    // One thread below normal priority: pictures must not compete with the detector.
    private val worker = Executors.newSingleThreadExecutor { task ->
        Thread({
            Process.setThreadPriority(Process.THREAD_PRIORITY_BACKGROUND)
            task.run()
        }, "test-session")
    }
    @Volatile private var closed = false

    private fun root() = File(activity.getExternalFilesDir(null) ?: error("No external storage"), "test-sessions")
        .apply { mkdirs() }

    init {
        channel.setMethodCallHandler { call, result ->
            try {
                when (call.method) {
                    "readEnabled" -> result.success(preferences.getBoolean("enabled", false))
                    "writeEnabled" -> {
                        preferences.edit().putBoolean("enabled", call.arguments == true).apply()
                        result.success(null)
                    }
                    "directory" -> result.success(root().absolutePath)
                    "metadata" -> result.success(metadata())
                    "saveFrame" -> {
                        val file = inside(call.argument<String>("path"))
                        val nv21 = call.argument<ByteArray>("nv21") ?: error("Frame required")
                        val width = call.argument<Int>("width")!!
                        val height = call.argument<Int>("height")!!
                        val stride = call.argument<Int>("stride")!!
                        val rotation = call.argument<Int>("rotation")!!
                        val quality = call.argument<Int>("quality")!!
                        background(result) { saveFrame(file, nv21, width, height, stride, rotation, quality); null }
                    }
                    "screenshot" -> screenshot(inside(call.argument<String>("path")), result)
                    "share" -> {
                        val directory = inside(call.argument<String>("directory"))
                        check(directory.isDirectory) { "No such session" }
                        background(result, { share(it as File) }) { zip(directory) }
                    }
                    else -> result.notImplemented()
                }
            } catch (error: Exception) { result.error("test_session", error.message, null) }
        }
    }

    /** Only files below test-sessions/ can be written or exported. */
    private fun inside(path: String?): File {
        val file = File(path ?: error("Path required")).canonicalFile
        check(file.startsWith(root().canonicalFile) && file != root().canonicalFile) { "Outside the test folder" }
        return file
    }

    private fun background(result: MethodChannel.Result, then: (Any?) -> Unit = {}, work: () -> Any?) {
        worker.execute {
            val outcome = runCatching(work)
            main.post {
                if (closed) return@post
                outcome.mapCatching(then).fold(
                    { result.success(null) },
                    { result.error("test_session", it.message ?: it.javaClass.simpleName, null) })
            }
        }
    }

    @Suppress("DEPRECATION")
    private fun metadata(): Map<String, Any?> {
        val info = activity.packageManager.getPackageInfo(activity.packageName, 0)
        return mapOf("app_version" to info.versionName,
            "app_build" to (if (Build.VERSION.SDK_INT >= 28) info.longVersionCode else info.versionCode.toLong()),
            "model" to Build.MODEL, "android_sdk" to Build.VERSION.SDK_INT)
    }

    private fun saveFrame(file: File, nv21: ByteArray, width: Int, height: Int, stride: Int, rotation: Int, quality: Int) {
        val upright = Nv21Rotate.rotate(nv21, width, height, stride, rotation)
        val turned = rotation == 90 || rotation == 270
        val outWidth = if (turned) height else width
        val outHeight = if (turned) width else height
        write(file) { stream ->
            check(YuvImage(upright, ImageFormat.NV21, outWidth, outHeight, null)
                .compressToJpeg(Rect(0, 0, outWidth, outHeight), quality, stream)) { "JPEG failed" }
        }
    }

    /** A half-written picture never appears under its final name. */
    private fun write(file: File, body: (java.io.OutputStream) -> Unit) {
        file.parentFile?.mkdirs()
        val temporary = File(file.path + ".tmp")
        try {
            temporary.outputStream().buffered().use(body)
            check(temporary.renameTo(file)) { "Rename failed" }
        } finally { temporary.delete() }
    }

    private fun surface(view: View): SurfaceView? {
        if (view is SurfaceView && view.width > 0 && view.holder.surface.isValid) return view
        if (view is ViewGroup) for (i in 0 until view.childCount) surface(view.getChildAt(i))?.let { return it }
        return null
    }

    /** Flutter draws camera, boxes and text into one SurfaceView; a window copy would leave a hole there. */
    private fun screenshot(file: File, result: MethodChannel.Result) {
        val root = activity.window.decorView
        val flutter = surface(root)
        val bitmap = Bitmap.createBitmap(flutter?.width ?: root.width, flutter?.height ?: root.height, Bitmap.Config.ARGB_8888)
        val done = PixelCopy.OnPixelCopyFinishedListener { code ->
            background(result) {
                try {
                    check(code == PixelCopy.SUCCESS) { "PixelCopy $code" }
                    write(file) { check(bitmap.compress(Bitmap.CompressFormat.PNG, 100, it)) { "PNG failed" } }
                } finally { bitmap.recycle() }
                null
            }
        }
        if (flutter != null) PixelCopy.request(flutter, bitmap, done, main)
        else PixelCopy.request(activity.window, bitmap, done, main)
    }

    private fun zip(directory: File): File {
        val exports = File(activity.getExternalFilesDir(null), "test-exports").apply { mkdirs() }
        val file = File(exports, "${directory.name}.zip")
        write(file) { stream ->
            ZipOutputStream(stream).use { zip ->
                zip.setLevel(Deflater.BEST_SPEED) // pictures are compressed already
                directory.walkTopDown().filter { it.isFile && !it.name.endsWith(".tmp") }.sorted().forEach { source ->
                    val name = source.relativeTo(directory.parentFile!!).invariantSeparatorsPath
                    zip.putNextEntry(ZipEntry(name).apply { time = source.lastModified() })
                    source.inputStream().use { it.copyTo(zip, 65536) }
                    zip.closeEntry()
                }
            }
        }
        return file
    }

    private fun share(file: File) {
        val uri = FileProvider.getUriForFile(activity, "${activity.packageName}.beta-reports", file)
        val intent = Intent(Intent.ACTION_SEND).apply {
            type = "application/zip"
            putExtra(Intent.EXTRA_STREAM, uri)
            putExtra(Intent.EXTRA_SUBJECT, file.name)
            clipData = ClipData.newUri(activity.contentResolver, file.name, uri)
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        }
        activity.startActivity(Intent.createChooser(intent, "Экспорт сессии"))
    }

    override fun close() {
        closed = true
        channel.setMethodCallHandler(null)
        worker.shutdown()
    }
}
