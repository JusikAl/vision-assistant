package kz.navisense.app

/**
 * Test-mode pictures: an NV21 camera frame turned clockwise to the way the
 * detector sees it, so boxes in frames.csv fit the picture as they are.
 * No Android classes here: covered by Nv21RotateTest.
 */
object Nv21Rotate {
    /** Returns tightly packed NV21; width and height swap for 90 and 270. */
    fun rotate(source: ByteArray, width: Int, height: Int, stride: Int, degrees: Int): ByteArray {
        require(width > 0 && height > 0 && width % 2 == 0 && height % 2 == 0 && stride >= width && stride % 2 == 0)
        require(degrees == 0 || degrees == 90 || degrees == 180 || degrees == 270)
        // The last chroma row may come without its padding.
        require(source.size >= stride * height + stride * (height / 2 - 1) + width)
        val out = ByteArray(width * height * 3 / 2)
        plane(source, 0, width, height, stride, degrees, 1, out, 0)
        plane(source, stride * height, width / 2, height / 2, stride, degrees, 2, out, width * height)
        return out
    }

    private fun plane(source: ByteArray, from: Int, columns: Int, rows: Int, stride: Int, degrees: Int,
                      cell: Int, out: ByteArray, to: Int) {
        val outColumns = if (degrees == 90 || degrees == 270) rows else columns
        for (y in 0 until rows) {
            var input = from + y * stride
            for (x in 0 until columns) {
                val index = when (degrees) {
                    90 -> x * outColumns + (rows - 1 - y)
                    180 -> (rows - 1 - y) * outColumns + (columns - 1 - x)
                    270 -> (columns - 1 - x) * outColumns + y
                    else -> y * outColumns + x
                }
                val target = to + index * cell
                out[target] = source[input]
                if (cell == 2) out[target + 1] = source[input + 1]
                input += cell
            }
        }
    }
}
