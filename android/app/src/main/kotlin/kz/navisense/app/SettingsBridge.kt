package kz.navisense.app

import android.app.Activity
import io.flutter.plugin.common.BinaryMessenger
import io.flutter.plugin.common.MethodChannel

/** User settings kept between launches ("navisense/settings", app_settings.dart). */
class SettingsBridge(activity: Activity, messenger: BinaryMessenger) {
    private val channel = MethodChannel(messenger, "navisense/settings")
    private val preferences = activity.getSharedPreferences("settings", Activity.MODE_PRIVATE)

    init {
        channel.setMethodCallHandler { call, result ->
            when (call.method) {
                "read" -> result.success(HashMap(preferences.all))
                "write" -> {
                    val values = call.arguments as? Map<*, *>
                    if (values == null || values.any { (key, value) -> key !is String || (value !is Boolean && value !is String) }) {
                        result.error("settings", "Expected a map of flags and names", null)
                    } else {
                        val editor = preferences.edit()
                        for ((key, value) in values) {
                            if (value is Boolean) editor.putBoolean(key as String, value)
                            else editor.putString(key as String, value as String)
                        }
                        editor.apply()
                        result.success(null)
                    }
                }
                else -> result.notImplemented()
            }
        }
    }

    fun close() { channel.setMethodCallHandler(null) }
}
