package kz.navisense.app

import java.io.ByteArrayOutputStream
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Test

class TombstoneTest {
    private fun varint(value: Long): ByteArray {
        val out = ByteArrayOutputStream(); var rest = value
        while (rest > 127) { out.write(((rest and 127) or 128).toInt()); rest = rest ushr 7 }
        out.write(rest.toInt())
        return out.toByteArray()
    }
    private fun number(field: Int, value: Long) = varint(field * 8L) + varint(value)
    private fun bytes(field: Int, data: ByteArray) = varint(field * 8L + 2) + varint(data.size.toLong()) + data
    private fun text(field: Int, value: String) = bytes(field, value.toByteArray())
    private fun frame(library: String) = bytes(4, number(1, 4096) + text(4, "free") + text(6, library))
    private fun thread(id: Long, name: String, vararg libraries: String) = bytes(16, number(1, id) +
        bytes(2, number(1, id) + text(2, name) + libraries.map(::frame).fold(ByteArray(0), ByteArray::plus)))

    @Test fun takesTheCrashedThreadOnly() {
        val summary = Tombstone.parse(number(5, 100) + number(6, 300) + text(2, "fingerprint") +
            text(14, "Scudo ERROR: corrupted chunk header\n at address 0x7882") +
            thread(100, "main", "/system/lib64/libart.so") +
            thread(300, "JNA Cleaner", "/system/lib64/libc.so", "/system/lib64/libc.so",
                "/data/app/~~secret/kz.navisense.app-1/lib/arm64/libjnidispatch.so"))
        assertEquals("JNA Cleaner", summary.thread)
        assertEquals("Scudo ERROR: corrupted chunk header at address 0x7882", summary.message)
        assertEquals(listOf("libc.so", "libjnidispatch.so"), summary.libraries)
    }

    @Test fun skipsFixedFieldsAndAMissingThread() {
        val fixed = varint(50 * 8L + 1) + ByteArray(8) + varint(51 * 8L + 5) + ByteArray(4)
        val summary = Tombstone.parse(fixed + number(6, 7))
        assertNull(summary.thread); assertNull(summary.message)
        assertEquals(emptyList<String>(), summary.libraries)
    }

    @Test fun refusesACutFile() {
        val whole = text(14, "abort")
        assertThrows(IllegalArgumentException::class.java) { Tombstone.parse(whole.copyOf(whole.size - 2)) }
        assertThrows(IllegalArgumentException::class.java) { Tombstone.parse(byteArrayOf(-128)) }
    }
}
