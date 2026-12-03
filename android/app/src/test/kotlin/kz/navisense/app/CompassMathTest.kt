package kz.navisense.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test
import kotlin.math.cos
import kotlin.math.sin

class CompassMathTest {
    /** Row-major matrix whose columns are the world directions of device X, Y, Z. */
    private fun matrix(x: DoubleArray, y: DoubleArray, z: DoubleArray) = floatArrayOf(
        x[0].toFloat(), y[0].toFloat(), z[0].toFloat(),
        x[1].toFloat(), y[1].toFloat(), z[1].toFloat(),
        x[2].toFloat(), y[2].toFloat(), z[2].toFloat(),
    )

    /** Phone upright (top edge up), back camera looking towards [azimuth]. */
    private fun upright(azimuth: Double): FloatArray {
        val a = Math.toRadians(azimuth)
        val forward = doubleArrayOf(sin(a), cos(a), 0.0)
        val right = doubleArrayOf(cos(a), -sin(a), 0.0)
        // Device Z points out of the screen, i.e. opposite to the camera.
        return matrix(right, doubleArrayOf(0.0, 0.0, 1.0), doubleArrayOf(-forward[0], -forward[1], 0.0))
    }

    @Test
    fun uprightPhoneUsesBackCameraDirection() {
        for (azimuth in listOf(0.0, 45.0, 90.0, 180.0, 270.0, 359.0)) {
            assertEquals(azimuth, CompassMath.heading(upright(azimuth))!!, 0.5)
        }
    }

    @Test
    fun flatPhoneUsesTopEdge() {
        val a = Math.toRadians(120.0)
        val top = doubleArrayOf(sin(a), cos(a), 0.0)
        val right = doubleArrayOf(cos(a), -sin(a), 0.0)
        val flat = matrix(right, top, doubleArrayOf(0.0, 0.0, 1.0))
        assertEquals(120.0, CompassMath.heading(flat)!!, 0.5)
    }

    @Test
    fun undefinedWhenNoAxisIsHorizontal() {
        // Degenerate input: both camera and top axes vertical.
        val degenerate = floatArrayOf(1f, 0f, 0f, 0f, 0f, 0f, 0f, 1f, -1f)
        assertNull(CompassMath.heading(degenerate))
    }

    @Test
    fun uprightPhoneHasLevelCameraAndNoRoll() {
        val r = upright(30.0)
        assertEquals(0.0, CompassMath.pitch(r), 0.5)
        assertEquals(0.0, CompassMath.roll(r), 0.5)
    }

    @Test
    fun cameraTiltedDownHasNegativePitch() {
        // Rotate the upright phone about its X axis so the camera looks 20 degrees down.
        val t = Math.toRadians(20.0)
        val forward = doubleArrayOf(0.0, cos(t), -sin(t))
        val top = doubleArrayOf(0.0, sin(t), cos(t))
        val r = matrix(doubleArrayOf(1.0, 0.0, 0.0), top, doubleArrayOf(-forward[0], -forward[1], -forward[2]))
        assertEquals(-20.0, CompassMath.pitch(r), 0.5)
        assertEquals(0.0, CompassMath.roll(r), 0.5)
        assertEquals(0.0, CompassMath.heading(r)!!, 0.5)
    }

    @Test
    fun fieldOfViewFromSensorAndFocalLength() {
        // 6.4 mm sensor side, 4.7 mm lens: about 68 degrees.
        assertEquals(68.5, CompassMath.fov(6.4, 4.7), 0.5)
    }
}
