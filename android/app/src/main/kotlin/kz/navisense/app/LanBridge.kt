package kz.navisense.app

import android.app.Activity
import io.flutter.plugin.common.BinaryMessenger
import io.flutter.plugin.common.MethodChannel

/** LAN server address, website device key and the user's 2GIS key ("navigation/lan"). */
class LanBridge(activity: Activity, messenger: BinaryMessenger) {
    private val channel = MethodChannel(messenger, "navigation/lan")
    private val preferences = activity.getSharedPreferences("lan", Activity.MODE_PRIVATE)
    // Separate file: the device key (revocable on the website) and the 2GIS
    // key are never backed up (android:allowBackup="false") and never logged.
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
                "readDgisKey" -> result.success(cloud.getString("dgis_key", null))
                "writeDgisKey" -> {
                    val key = call.arguments as? String
                    if (key != null && !DGIS_KEY.matches(key)) result.error("key", "Invalid 2GIS key", null)
                    else {
                        cloud.edit().apply {
                            if (key == null) remove("dgis_key") else putString("dgis_key", key)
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
        // Same rule as DgisAccess.isDgisKey; test/dgis_access_test.dart compares the two.
        val DGIS_KEY = Regex("^(?!navi_|sk-)[A-Za-z0-9-]{8,80}$")
        // Same alphabet and length as backend/pairing.py and tls_pinning.dart;
        // test/tls_pinning_test.dart compares the three.
        val PAIRING_CODE = Regex("^[ABCDEFGHJKLMNPQRSTUVWXYZ23456789]{12}$")
    }
}
