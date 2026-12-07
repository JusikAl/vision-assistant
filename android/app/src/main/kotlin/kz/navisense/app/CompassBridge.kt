package kz.navisense.app

import android.content.Context
import android.hardware.GeomagneticField
import android.hardware.Sensor
import android.hardware.SensorEvent
import android.hardware.SensorEventListener
import android.hardware.SensorManager
import android.os.SystemClock
import io.flutter.plugin.common.BinaryMessenger
import io.flutter.plugin.common.EventChannel
import io.flutter.plugin.common.MethodChannel
import android.hardware.camera2.CameraCharacteristics
import android.hardware.camera2.CameraManager
import kotlin.math.asin
import kotlin.math.atan
import kotlin.math.atan2
import kotlin.math.hypot

/**
 * Compass for navigation ("Магнум впереди слева" while standing still).
 * The sensor runs only while Dart listens; events are throttled to ~5 Hz.
 * Heading is magnetic, degrees clockwise from north, in the direction the
 * back camera looks (phone held upright on the camera screen) or, when the
 * phone lies flat, the direction of its top edge.
 */
class CompassBridge(context: Context, messenger: BinaryMessenger) : AutoCloseable {
    private val sensors = context.getSystemService(Context.SENSOR_SERVICE) as? SensorManager
    private val sensor: Sensor? = sensors?.getDefaultSensor(Sensor.TYPE_ROTATION_VECTOR)
        ?: sensors?.getDefaultSensor(Sensor.TYPE_GEOMAGNETIC_ROTATION_VECTOR)
    private val channel = EventChannel(messenger, "navisense/compass/events")
    private val cameraChannel = MethodChannel(messenger, "navisense/camera")
    private val compassChannel = MethodChannel(messenger, "navisense/compass")
    private var listener: SensorEventListener? = null

    init {
        cameraChannel.setMethodCallHandler { call, result ->
            if (call.method == "backCameraFov") result.success(backCameraFov(context))
            else result.notImplemented()
        }
        // The rotation vector points to magnetic north; bearings between
        // coordinates are true. Dart adds this declination to the heading.
        compassChannel.setMethodCallHandler { call, result ->
            val lat = call.argument<Double>("lat")
            val lon = call.argument<Double>("lon")
            if (call.method != "declination") result.notImplemented()
            else if (lat == null || lon == null || !lat.isFinite() || !lon.isFinite()) {
                result.error("args", "lat and lon required", null)
            } else {
                result.success(GeomagneticField(lat.toFloat(), lon.toFloat(), 0f,
                    System.currentTimeMillis()).declination.toDouble())
            }
        }
        channel.setStreamHandler(object : EventChannel.StreamHandler {
            override fun onListen(arguments: Any?, events: EventChannel.EventSink) {
                stop()
                val manager = sensors
                val target = sensor
                if (manager == null || target == null) {
                    events.error("no_compass", "Rotation vector sensor is unavailable", null)
                    return
                }
                val matrix = FloatArray(9)
                var lastSent = 0L
                var accuracy = SensorManager.SENSOR_STATUS_ACCURACY_MEDIUM
                val sensorListener = object : SensorEventListener {
                    override fun onSensorChanged(event: SensorEvent) {
                        val now = SystemClock.elapsedRealtime()
                        if (now - lastSent < THROTTLE_MS) return
                        SensorManager.getRotationMatrixFromVector(matrix, event.values)
                        val heading = CompassMath.heading(matrix)
                        val pitch = CompassMath.pitch(matrix)
                        val roll = CompassMath.roll(matrix)
                        lastSent = now
                        events.success(mapOf("heading" to heading, "accuracy" to accuracy,
                            "pitch" to pitch, "roll" to roll))
                    }

                    override fun onAccuracyChanged(changed: Sensor, value: Int) {
                        accuracy = value
                    }
                }
                listener = sensorListener
                manager.registerListener(sensorListener, target, SensorManager.SENSOR_DELAY_UI)
            }

            override fun onCancel(arguments: Any?) = stop()
        })
    }

    private fun stop() {
        listener?.let { sensors?.unregisterListener(it) }
        listener = null
    }

    override fun close() {
        stop()
        channel.setStreamHandler(null)
        cameraChannel.setMethodCallHandler(null)
        compassChannel.setMethodCallHandler(null)
    }

    /** Field of view (degrees) along the long sensor side of the main back camera. */
    private fun backCameraFov(context: Context): Double? = runCatching {
        val manager = context.getSystemService(Context.CAMERA_SERVICE) as CameraManager
        val id = manager.cameraIdList.firstOrNull {
            manager.getCameraCharacteristics(it).get(CameraCharacteristics.LENS_FACING) ==
                CameraCharacteristics.LENS_FACING_BACK
        } ?: return null
        val info = manager.getCameraCharacteristics(id)
        val focal = info.get(CameraCharacteristics.LENS_INFO_AVAILABLE_FOCAL_LENGTHS)?.firstOrNull()
        val size = info.get(CameraCharacteristics.SENSOR_INFO_PHYSICAL_SIZE)
        if (focal == null || size == null || focal <= 0f) return null
        CompassMath.fov(maxOf(size.width, size.height).toDouble(), focal.toDouble())
    }.getOrNull()

    companion object {
        const val THROTTLE_MS = 200L
    }
}

object CompassMath {
    /** Below this horizontal length the direction is undefined (axis points up/down). */
    private const val MIN_HORIZONTAL = 0.35

    /**
     * [r] is the row-major device→world rotation matrix from
     * SensorManager.getRotationMatrixFromVector (world axes: X east, Y north, Z up).
     * The back camera looks along device -Z; the top edge is device +Y.
     */
    /** Elevation of the back-camera axis, degrees: negative when it looks down. */
    fun pitch(r: FloatArray): Double {
        require(r.size >= 9)
        return Math.toDegrees(asin((-r[8].toDouble()).coerceIn(-1.0, 1.0)))
    }

    /** Sideways tilt of an upright phone, degrees (0 when the top edge points up). */
    fun roll(r: FloatArray): Double {
        require(r.size >= 9)
        return Math.toDegrees(atan2(r[6].toDouble(), r[7].toDouble()))
    }

    fun fov(sensorMm: Double, focalMm: Double): Double = Math.toDegrees(2 * atan(sensorMm / (2 * focalMm)))

    fun heading(r: FloatArray): Double? {
        require(r.size >= 9)
        val camera = Triple(-r[2].toDouble(), -r[5].toDouble(), -r[8].toDouble())
        val top = Triple(r[1].toDouble(), r[4].toDouble(), r[7].toDouble())
        val axis = if (hypot(camera.first, camera.second) >= MIN_HORIZONTAL) camera
        else if (hypot(top.first, top.second) >= MIN_HORIZONTAL) top
        else return null
        val degrees = Math.toDegrees(atan2(axis.first, axis.second))
        return (degrees + 360.0) % 360.0
    }
}
