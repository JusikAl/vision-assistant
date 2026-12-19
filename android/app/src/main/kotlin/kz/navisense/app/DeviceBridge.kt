package kz.navisense.app

import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.media.AudioAttributes
import android.os.BatteryManager
import android.os.Build
import android.os.PowerManager
import android.os.VibrationAttributes
import android.os.VibrationEffect
import android.os.Vibrator
import android.os.VibratorManager
import io.flutter.plugin.common.BinaryMessenger
import io.flutter.plugin.common.MethodChannel

/**
 * Haptic patterns (second alert channel for noisy streets) and device health
 * (thermal status, battery) for adaptive frame rate. Local only, no polling here:
 * Dart asks on its own schedule.
 */
class DeviceBridge(private val context: Context, messenger: BinaryMessenger) : AutoCloseable {
    private val channel = MethodChannel(messenger, "navisense/device")
    private val vibrator: Vibrator? =
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            (context.getSystemService(Context.VIBRATOR_MANAGER_SERVICE) as? VibratorManager)?.defaultVibrator
        } else {
            @Suppress("DEPRECATION")
            context.getSystemService(Context.VIBRATOR_SERVICE) as? Vibrator
        }

    init {
        channel.setMethodCallHandler { call, result ->
            try {
                when (call.method) {
                    "vibrate" -> {
                        val timings = call.argument<List<Number>>("timings")?.map { it.toLong() }
                            ?: error("timings required")
                        check(timings.isNotEmpty() && timings.size <= 32 && timings.all { it in 0..2000 })
                        result.success(vibrate(timings.toLongArray(), call.argument<Boolean>("alarm") == true))
                    }
                    "cancelVibration" -> {
                        vibrator?.cancel()
                        result.success(null)
                    }
                    "health" -> result.success(health())
                    else -> result.notImplemented()
                }
            } catch (error: Exception) {
                result.error("device_failed", error.message, null)
            }
        }
    }

    /**
     * timings: off, on, off, on... in milliseconds (Android waveform format).
     * alarm: Android drops vibrations of an app that is no longer on screen
     * unless their usage is an alarm (or a ringtone, a notification).
     */
    private fun vibrate(timings: LongArray, alarm: Boolean): Boolean {
        val target = vibrator ?: return false
        if (!target.hasVibrator()) return false
        val effect = VibrationEffect.createWaveform(timings, -1)
        if (!alarm) {
            target.vibrate(effect)
        } else if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            target.vibrate(effect, VibrationAttributes.createForUsage(VibrationAttributes.USAGE_ALARM))
        } else {
            @Suppress("DEPRECATION")
            target.vibrate(effect, AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_ALARM).build())
        }
        return true
    }

    private fun health(): Map<String, Any?> {
        val power = context.getSystemService(Context.POWER_SERVICE) as PowerManager
        val battery = context.registerReceiver(null, IntentFilter(Intent.ACTION_BATTERY_CHANGED))
        val level = battery?.getIntExtra(BatteryManager.EXTRA_LEVEL, -1) ?: -1
        val scale = battery?.getIntExtra(BatteryManager.EXTRA_SCALE, -1) ?: -1
        val status = battery?.getIntExtra(BatteryManager.EXTRA_STATUS, -1) ?: -1
        val temperature = battery?.getIntExtra(BatteryManager.EXTRA_TEMPERATURE, Int.MIN_VALUE)
        return mapOf(
            // PowerManager.THERMAL_STATUS_*: 0 none .. 6 shutdown; -1 unknown (API < 29).
            "thermal_status" to if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) power.currentThermalStatus else -1,
            "battery_percent" to if (level >= 0 && scale > 0) level * 100 / scale else null,
            "charging" to (status == BatteryManager.BATTERY_STATUS_CHARGING || status == BatteryManager.BATTERY_STATUS_FULL),
            "battery_celsius" to temperature?.takeIf { it != Int.MIN_VALUE }?.let { it / 10.0 },
            "power_save" to power.isPowerSaveMode,
        )
    }

    override fun close() {
        channel.setMethodCallHandler(null)
        vibrator?.cancel()
    }
}
