package kz.navisense.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.math.abs
import kotlin.math.cos
import kotlin.math.sin

class OcrMathTest {
    @Test
    fun detectorSizeIsBoundedMultipleOf32() {
        assertEquals(544 to 960, OcrMath.detSize(720, 1280))
        assertEquals(320 to 224, OcrMath.detSize(320, 230))
        assertEquals(32 to 960, OcrMath.detSize(10, 4000))
    }

    @Test
    fun recognizerWidthKeepsAspect() {
        assertEquals(480, OcrMath.recWidth(200, 20))
        assertEquals(8, OcrMath.recWidth(2, 100))
        assertEquals(3200, OcrMath.recWidth(10000, 10))
    }

    @Test
    fun componentsBecomeUnclippedBoxes() {
        val w = 20; val h = 10
        val prob = FloatArray(w * h)
        for (y in 2..5) for (x in 2..11) prob[y * w + x] = 0.9f   // 10 x 4 text line
        for (y in 7..8) for (x in 15..19) prob[y * w + x] = 0.4f  // weak blob: rejected
        prob[0] = 0.95f                                          // single pixel: too small
        val box = OcrMath.boxes(prob, w, h).single()
        val d = 10 * 4 * 1.5 / (2 * 14)                          // DB unclip offset
        assertBox(OcrBox(7.0, 4.0, 10 + 2 * d, 4 + 2 * d, 0.0), box, 1e-9)
        // The map is half the picture's size: boxes are in picture pixels.
        assertBox(OcrBox(14.0, 8.0, 20 + 4 * d, 8 + 4 * d, 0.0), OcrMath.boxes(prob, w, h, 0.5, 0.5).single(), 1e-9)
    }

    /** A 60 x 12 line drawn at [angle] around the middle of a 100 x 100 map. */
    private fun line(angle: Double): FloatArray {
        val c = cos(Math.toRadians(angle)); val s = sin(Math.toRadians(angle))
        return FloatArray(100 * 100) { i ->
            val x = i % 100 + 0.5 - 50; val y = i / 100 + 0.5 - 50
            if (abs(x * c + y * s) <= 30 && abs(y * c - x * s) <= 6) 0.9f else 0f
        }
    }

    @Test
    fun tiltedLineGetsATurnedBox() {
        for (angle in listOf(0.0, 5.0, -10.0, 20.0, -30.0, 44.0)) {
            val box = OcrMath.boxes(line(angle), 100, 100).single()
            val d = 60 * 12 * 1.5 / (2 * 72)
            assertBox(OcrBox(50.0, 50.0, 60 + 2 * d, 12 + 2 * d, angle), box, 3.0)
        }
    }

    @Test
    fun phoneRollTellsWhichSideIsUp() {
        // The phone on its side or upside down: the text runs down, up or backwards.
        for (roll in listOf(90.0, -90.0, 180.0, 60.0)) {
            val box = OcrMath.boxes(line(roll), 100, 100, expected = roll + 7).single()
            assertEquals(roll, box.angle, 3.0)
            assertTrue(box.width > 2 * box.height)
        }
        // Without the sensor the same picture is a tall box of level text.
        val blind = OcrMath.boxes(line(90.0), 100, 100).single()
        assertEquals(0.0, blind.angle, 3.0)
        assertTrue(blind.height > 2 * blind.width)
    }

    private fun assertBox(expected: OcrBox, actual: OcrBox, delta: Double) {
        assertEquals(expected.cx, actual.cx, delta); assertEquals(expected.cy, actual.cy, delta)
        assertEquals(expected.width, actual.width, delta); assertEquals(expected.height, actual.height, delta)
        assertEquals(expected.angle, actual.angle, delta)
    }

    @Test
    fun sidewaysPictureIsTurnedByQuarters() {
        val turns = mapOf(0.0 to 0, 20.0 to 0, -44.0 to 0, 46.0 to 1, 90.0 to 1,
            -90.0 to -1, -120.0 to -1, 170.0 to 2, -179.0 to -2)
        for ((roll, expected) in turns) assertEquals("$roll", expected, OcrMath.quarterTurns(roll))
    }

    @Test
    fun ctcMergesRepeatsAndSkipsBlanks() {
        val labels = OcrMath.labels("А\nБ\n")
        assertEquals(listOf("", "А", "Б", " "), labels)
        // Steps: А, А, blank, А, Б, space
        val best = intArrayOf(1, 1, 0, 1, 2, 3)
        val probs = FloatArray(best.size * 4) { 0.05f }
        best.forEachIndexed { t, c -> probs[t * 4 + c] = 0.85f }
        val (text, score) = OcrMath.ctcDecode(probs, best.size, 4, labels)
        assertEquals("ААБ ", text)
        assertEquals(0.85f, score, 1e-6f)
        assertTrue(OcrMath.ctcDecode(FloatArray(8) { if (it % 4 == 0) 1f else 0f }, 2, 4, labels).first.isEmpty())
    }
}
