package com.example.camera

/** PCM16 LE framing, including odd byte boundaries. Callback must consume synchronously. */
class WakePcmFramer {
    private val block = ShortArray(1280)
    private var samples = 0
    private var lowByte = -1
    fun reset() { samples = 0; lowByte = -1 }
    fun accept(bytes: ByteArray, count: Int = bytes.size, consume: (ShortArray) -> Unit) {
        require(count in 0..bytes.size)
        for (i in 0 until count) {
            val value = bytes[i].toInt() and 255
            if (lowByte < 0) lowByte = value
            else {
                block[samples++] = (lowByte or (value shl 8)).toShort()
                lowByte = -1
                if (samples == block.size) { consume(block); samples = 0 }
            }
        }
    }
}

class WakeActivationGate(private val threshold: Float = .88f) {
    private var remaining = 0
    fun accept(score: Float, suppress: Boolean = false): Boolean {
        if (remaining > 0) { remaining--; return false }
        if (suppress || !score.isFinite() || score < threshold) return false
        remaining = 19
        return true
    }
}
