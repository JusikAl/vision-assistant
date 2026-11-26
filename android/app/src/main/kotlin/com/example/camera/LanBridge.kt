package com.example.camera

import android.app.Activity
import io.flutter.plugin.common.BinaryMessenger
import io.flutter.plugin.common.MethodChannel

class LanBridge(activity: Activity, messenger: BinaryMessenger) {
    private val channel = MethodChannel(messenger, "navigation/lan")
    private val preferences = activity.getSharedPreferences("lan", Activity.MODE_PRIVATE)
    init {
        channel.setMethodCallHandler { call, result ->
            when (call.method) {
                "readAddress" -> result.success(preferences.getString("verified_address", null))
                "writeAddress" -> {
                    val address = call.arguments as? String
                    if (address == null || address.length > 100) result.error("address", "Invalid address", null)
                    else {
                        preferences.edit().putString("verified_address", address).apply()
                        result.success(null)
                    }
                }
                else -> result.notImplemented()
            }
        }
    }
    fun close() { channel.setMethodCallHandler(null) }
}
