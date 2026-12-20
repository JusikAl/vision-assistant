package kz.navisense.app

import android.app.ActivityManager
import android.app.ApplicationExitInfo
import android.content.Context
import android.os.Build
import java.io.InputStream

/**
 * Why the app last closed by itself, from Android's own record (Android 11+).
 * Only the kind, the time, the thread, the abort message and the names of the
 * libraries on the stack are kept: no memory, no log lines, no file paths.
 */
object LastCrash {
    /** A tombstone is usually about 1 MB. */
    private const val MAX_TRACE_BYTES = 8 * 1024 * 1024

    fun read(context: Context): Map<String, Any?> {
        if (Build.VERSION.SDK_INT < 30) return mapOf("supported" to false)
        val manager = context.getSystemService(ActivityManager::class.java)
        val exit = manager.getHistoricalProcessExitReasons(context.packageName, 0, 0)
            .firstOrNull { kind(it.reason) != null } ?: return mapOf("supported" to true)
        val native = if (exit.reason == ApplicationExitInfo.REASON_CRASH_NATIVE) {
            try {
                exit.traceInputStream?.use { Tombstone.parse(readLimited(it)) }
            } catch (_: Exception) { null } // The kind and the time are still known.
        } else null
        return mapOf("supported" to true, "kind" to kind(exit.reason), "time_ms" to exit.timestamp,
            "thread" to native?.thread, "message" to native?.message, "libraries" to native?.libraries)
    }

    private fun kind(reason: Int): String? = when (reason) {
        ApplicationExitInfo.REASON_CRASH -> "java"
        ApplicationExitInfo.REASON_CRASH_NATIVE -> "native"
        ApplicationExitInfo.REASON_ANR -> "anr"
        ApplicationExitInfo.REASON_LOW_MEMORY -> "low_memory"
        else -> null
    }

    private fun readLimited(input: InputStream): ByteArray {
        val out = java.io.ByteArrayOutputStream()
        val buffer = ByteArray(64 * 1024)
        while (true) {
            val count = input.read(buffer)
            if (count < 0) return out.toByteArray()
            check(out.size() + count <= MAX_TRACE_BYTES) { "Tombstone too large" }
            out.write(buffer, 0, count)
        }
    }
}

/**
 * The few fields needed from Android's tombstone protobuf:
 * system/core/debuggerd/proto/tombstone.proto.
 */
object Tombstone {
    class Summary(val thread: String?, val message: String?, val libraries: List<String>)

    private const val TID = 6
    private const val ABORT_MESSAGE = 14
    private const val THREADS = 16
    private const val FRAMES = 4
    private const val MAX_TEXT = 160
    private const val MAX_LIBRARIES = 4

    fun parse(bytes: ByteArray): Summary {
        var tid = 0L
        var message: String? = null
        val threads = mutableMapOf<Long, ByteArray>()
        fields(bytes) { field, number, data ->
            when {
                field == TID && data == null -> tid = number
                field == ABORT_MESSAGE && data != null -> message = text(data)
                field == THREADS && data != null -> { // map entry: id, Thread
                    var id = 0L; var thread = ByteArray(0)
                    fields(data) { key, value, body ->
                        if (key == 1 && body == null) id = value
                        if (key == 2 && body != null) thread = body
                    }
                    threads[id] = thread
                }
            }
        }
        var name: String? = null
        val libraries = linkedSetOf<String>()
        threads[tid]?.let { thread ->
            fields(thread) { field, _, data ->
                if (field == 2 && data != null) name = text(data)
                if (field == FRAMES && data != null) fields(data) { key, _, file ->
                    if (key == 6 && file != null) {
                        val library = String(file, Charsets.UTF_8).substringAfterLast('/')
                        if (library.isNotBlank()) libraries.add(library.take(64))
                    }
                }
            }
        }
        return Summary(name, message, libraries.take(MAX_LIBRARIES))
    }

    private fun text(data: ByteArray): String =
        String(data, Charsets.UTF_8).replace(Regex("\\s+"), " ").trim().take(MAX_TEXT)

    /** Calls [visit] with (field, number, null) or (field, 0, bytes). */
    private fun fields(bytes: ByteArray, visit: (Int, Long, ByteArray?) -> Unit) {
        var at = 0
        fun varint(): Long {
            var value = 0L; var shift = 0
            while (true) {
                require(at < bytes.size && shift < 64) { "Broken tombstone" }
                val byte = bytes[at++].toInt()
                value = value or ((byte and 127).toLong() shl shift)
                if (byte and 128 == 0) return value
                shift += 7
            }
        }
        while (at < bytes.size) {
            val tag = varint()
            val field = (tag ushr 3).toInt()
            when ((tag and 7).toInt()) {
                0 -> visit(field, varint(), null)
                1 -> at += 8
                2 -> {
                    val size = varint()
                    require(size in 0..(bytes.size - at).toLong()) { "Broken tombstone" }
                    val end = at + size.toInt()
                    visit(field, 0, bytes.copyOfRange(at, end))
                    at = end
                }
                5 -> at += 4
                else -> throw IllegalArgumentException("Broken tombstone")
            }
        }
    }
}
