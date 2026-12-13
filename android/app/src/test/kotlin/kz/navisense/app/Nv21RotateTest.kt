package kz.navisense.app

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertThrows
import org.junit.Test

class Nv21RotateTest {
    // 4x2 luma, stride 6 (two padding bytes), one chroma row of two VU pairs.
    private val frame = byteArrayOf(
        1, 2, 3, 4, 99, 99,
        5, 6, 7, 8, 99, 99,
        10, 11, 20, 21, 99, 99)

    private fun turn(degrees: Int) = Nv21Rotate.rotate(frame, 4, 2, 6, degrees)

    @Test fun `zero only drops the padding`() =
        assertArrayEquals(byteArrayOf(1, 2, 3, 4, 5, 6, 7, 8, 10, 11, 20, 21), turn(0))

    @Test fun `90 turns clockwise and keeps VU pairs together`() =
        assertArrayEquals(byteArrayOf(5, 1, 6, 2, 7, 3, 8, 4, 10, 11, 20, 21), turn(90))

    @Test fun `180 reverses pixels but not VU order`() =
        assertArrayEquals(byteArrayOf(8, 7, 6, 5, 4, 3, 2, 1, 20, 21, 10, 11), turn(180))

    @Test fun `270 turns counter-clockwise`() =
        assertArrayEquals(byteArrayOf(4, 8, 3, 7, 2, 6, 1, 5, 20, 21, 10, 11), turn(270))

    @Test fun `a short buffer is refused`() {
        assertThrows(IllegalArgumentException::class.java) { Nv21Rotate.rotate(ByteArray(10), 4, 2, 6, 90) }
    }
}
