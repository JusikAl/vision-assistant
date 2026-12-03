package kz.navisense.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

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
        val boxes = OcrMath.boxes(prob, w, h)
        assertEquals(1, boxes.size)
        val d = 10 * 4 * 1.5f / (2 * 14)                         // DB unclip offset
        assertEquals(OcrBox(0f, 0f, 12 + d, 6 + d), boxes[0]) // clamped at the image edge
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
