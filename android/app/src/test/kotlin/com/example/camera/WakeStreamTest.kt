package com.example.camera

import org.junit.Assert.*
import org.junit.Test

class WakeStreamTest {
    @Test fun preservesSamplesAcrossOddAndLargeChunks() {
        val source = ShortArray(1280 * 4 + 17) { (it * 131).toShort() }
        val pcm = ByteArray(source.size * 2)
        source.forEachIndexed { i, value ->
            pcm[2*i] = value.toByte(); pcm[2*i+1] = (value.toInt() shr 8).toByte()
        }
        for (size in listOf(1, 2, 511, 2560, 4097, pcm.size)) {
            val framer = WakePcmFramer()
            val actual = mutableListOf<Short>()
            var offset = 0
            while (offset < pcm.size) {
                val end = minOf(offset + size, pcm.size)
                framer.accept(pcm.copyOfRange(offset, end)) { actual.addAll(it.toList()) }
                offset = end
            }
            assertArrayEquals(source.copyOf(1280 * 4), actual.toShortArray())
        }
    }

    @Test fun keepsRemainderUntilNextCallbackAndClearsOnReset() {
        val framer = WakePcmFramer()
        var blocks = 0
        framer.accept(ByteArray(2559)) { blocks++ }
        assertEquals(0, blocks)
        framer.accept(byteArrayOf(0)) { blocks++ }
        assertEquals(1, blocks)
        framer.accept(ByteArray(2559)) { blocks++ }
        framer.reset()
        framer.accept(byteArrayOf(0)) { blocks++ }
        assertEquals(1, blocks)
    }

    @Test fun thresholdInclusiveAndExactlyNineteenSuppressedHops() {
        val gate = WakeActivationGate()
        assertFalse(gate.accept(.87999f))
        assertFalse(gate.accept(Float.NaN))
        assertFalse(gate.accept(Float.POSITIVE_INFINITY))
        assertFalse(gate.accept(.99f, suppress = true))
        assertTrue(gate.accept(.88f))
        repeat(19) { assertFalse(gate.accept(.99f)) }
        assertTrue(gate.accept(.99f))
    }
}
