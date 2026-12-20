package kz.navisense.app

import android.app.Activity
import android.content.ClipData
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import androidx.core.content.FileProvider
import io.flutter.plugin.common.BinaryMessenger
import io.flutter.plugin.common.MethodChannel
import org.json.JSONObject
import java.io.File
import java.security.MessageDigest

/** No device identifier, telemetry upload, audio or images. Share only on a UI action. */
class BetaBridge(private val activity: Activity, messenger: BinaryMessenger) : AutoCloseable {
    private val channel = MethodChannel(messenger, "navigation/beta")
    private val preferences = activity.getSharedPreferences("beta", Activity.MODE_PRIVATE)
    init {
        channel.setMethodCallHandler { call, result ->
            try {
                when (call.method) {
                    "metadata" -> result.success(metadata())
                    // Off the main thread: the crash record can be about 1 MB.
                    "lastCrash" -> Thread {
                        val crash = try { LastCrash.read(activity) } catch (_: Exception) { null }
                        activity.runOnUiThread { result.success(crash) }
                    }.start()
                    // Geo-context experiment logs (developer setting, off by default):
                    // app-specific external storage, pulled with adb; no permission needed.
                    "experimentDir" -> {
                        val directory = File(activity.getExternalFilesDir(null), "geo-experiment").apply { mkdirs() }
                        result.success(directory.absolutePath)
                    }
                    "acceptWelcome" -> {
                        preferences.edit().putBoolean("welcome_v1", true).apply()
                        result.success(null)
                    }
                    "shareReport" -> {
                        val text = call.argument<String>("json") ?: error("Report required")
                        check(text.toByteArray(Charsets.UTF_8).size <= 131072) { "Report too large" }
                        val report = JSONObject(text)
                        val allowed = setOf("schema", "app", "device", "statuses", "metrics", "counters",
                            "last_command", "errors", "voice_trials", "privacy", "field_events")
                        check(report.keys().asSequence().all { it in allowed } && report.getInt("schema") == 1)
                        val directory = File(activity.getExternalFilesDir(null), "beta-reports").apply { mkdirs() }
                        // Explicitly exported reports are user data; keep prior files.
                        val file = File(directory, "beta-${System.currentTimeMillis()}.json")
                        file.writeText(text, Charsets.UTF_8)
                        val uri = FileProvider.getUriForFile(activity, "${activity.packageName}.beta-reports", file)
                        val intent = Intent(Intent.ACTION_SEND).apply {
                            type = "application/json"
                            putExtra(Intent.EXTRA_STREAM, uri)
                            clipData = ClipData.newUri(activity.contentResolver, "Диагностика беты", uri)
                            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
                        }
                        activity.startActivity(Intent.createChooser(intent, "Поделиться диагностикой"))
                        result.success(null) // chooser opened; delivery is not asserted
                    }
                    else -> result.notImplemented()
                }
            } catch (_: Exception) { result.error("beta_operation_failed", "Операция недоступна. Повторите попытку.", null) }
        }
    }
    @Suppress("DEPRECATION")
    private fun metadata(): Map<String, Any?> {
        val manager = activity.packageManager
        val info = manager.getPackageInfo(activity.packageName,
            if (Build.VERSION.SDK_INT >= 28) PackageManager.GET_SIGNING_CERTIFICATES else PackageManager.GET_SIGNATURES)
        val signatures = if (Build.VERSION.SDK_INT >= 28) info.signingInfo?.apkContentsSigners else info.signatures
        val certificate = signatures?.firstOrNull()?.toByteArray()?.let {
            MessageDigest.getInstance("SHA-256").digest(it).joinToString("") { b -> "%02x".format(b.toInt() and 255) }
        }
        return mapOf("version_name" to info.versionName,
            "version_code" to (if (Build.VERSION.SDK_INT >= 28) info.longVersionCode else info.versionCode.toLong()),
            "application_id" to activity.packageName, "android_sdk" to Build.VERSION.SDK_INT,
            "abis" to Build.SUPPORTED_ABIS.toList(), "model" to Build.MODEL,
            "signing_certificate_sha256" to certificate,
            "welcome_accepted" to preferences.getBoolean("welcome_v1", false))
    }
    override fun close() { channel.setMethodCallHandler(null) }
}
