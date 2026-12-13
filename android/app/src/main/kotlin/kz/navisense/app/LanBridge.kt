package kz.navisense.app

import android.app.Activity
import io.flutter.plugin.common.BinaryMessenger
import io.flutter.plugin.common.MethodChannel

/** LAN server address and the website device key ("navigation/lan"). */
class LanBridge(activity: Activity, messenger: BinaryMessenger) {
    private val channel = MethodChannel(messenger, "navigation/lan")
    private val preferences = activity.getSharedPreferences("lan", Activity.MODE_PRIVATE)
    // Separate file: the device key is revocable on the website, never backed
    // up (android:allowBackup="false") and never logged.
    private val cloud = activity.getSharedPreferences("cloud", Activity.MODE_PRIVATE)
    init {
        channel.setMethodCallHandler { call, result ->
            when (call.method) {
                "readAddress" -> result.success(preferences.getString("verified_address", null))
                "writeAddress" -> {
                    val address = call.arguments as? String
                    if (address == null || address.length > 200) result.error("address", "Invalid address", null)
                    else {
                        preferences.edit().putString("verified_address", address).apply()
                        result.success(null)
                    }
                }
                "readPairingCode" -> result.success(preferences.getString("pairing_code", null))
                "writePairingCode" -> {
                    val code = call.arguments as? String
                    if (code != null && !PAIRING_CODE.matches(code)) result.error("code", "Invalid pairing code", null)
                    else {
                        preferences.edit().apply {
                            if (code == null) remove("pairing_code") else putString("pairing_code", code)
                        }.apply()
                        result.success(null)
                    }
                }
                "readCloudToken" -> result.success(cloud.getString("device_token", null))
                "writeCloudToken" -> {
                    val token = call.arguments as? String
                    if (token != null && !DEVICE_KEY.matches(token)) result.error("token", "Invalid device key", null)
                    else {
                        cloud.edit().apply {
                            if (token == null) remove("device_token") else putString("device_token", token)
                        }.apply()
                        result.success(null)
                    }
                }
                else -> result.notImplemented()
            }
        }
    }
    fun close() { channel.setMethodCallHandler(null) }

    private companion object {
        val DEVICE_KEY = Regex("^navi_[A-Za-z0-9_-]{20,90}$")
        // Same alphabet and length as backend/pairing.py and tls_pinning.dart;
        // test/tls_pinning_test.dart compares the three.
        val PAIRING_CODE = Regex("^[ABCDEFGHJKLMNPQRSTUVWXYZ23456789]{12}$")
    }
}
