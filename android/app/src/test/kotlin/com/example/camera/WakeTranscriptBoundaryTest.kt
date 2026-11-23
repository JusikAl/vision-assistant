package com.example.camera

import org.junit.Assert.*
import org.junit.Test

class WakeTranscriptBoundaryTest {
    private val commands = setOf("что впереди", "опиши окружение", "начать")
    private fun drop(prefix: String, start: Double = 0.0, end: Double = .3,
                     boundary: Double = 400.0, next: Double = .9,
                     rest: String = "что впереди"): Int {
        val words = listOf(AlignedWord(prefix, start, end)) +
            rest.split(" ").mapIndexed { i, word -> AlignedWord(word, next + i * .3, next + (i + 1) * .3) }
        return WakeTranscriptBoundary.dropCount("$prefix $rest", words, boundary, commands)
    }
    @Test fun observedAliasesBeforeWakeBoundaryAreRemoved() {
        assertEquals(1, drop("вы"))
        assertEquals(1, drop("ты", end = .21, rest = "опиши окружение"))
    }
    @Test fun postBoundaryWordsAndOverlappingCommandArePreserved() {
        assertEquals(0, drop("ты", start = .5, end = .8))
        assertEquals(0, drop("вы", end = .401))
        assertEquals(0, drop("ты", next = .35))
    }
    @Test fun negationAndContextNeverDiscarded() {
        for (guard in listOf("не", "нет", "как", "почему", "[unk]", "я"))
            assertEquals(0, drop(guard))
        assertEquals(0, drop("ты", rest = "не начать"))
        assertEquals(0, drop("вы", rest = "как начать"))
    }
    @Test fun manualSessionsAndBadTimingsCannotNormalize() {
        assertEquals(0, drop("ты", boundary = 0.0))
        assertEquals(0, drop("ты", start = -.1))
        assertEquals(0, drop("ты", end = Double.NaN))
        assertEquals(0, drop("вы", next = Double.NaN))
        assertEquals(0, WakeTranscriptBoundary.dropCount("ты что впереди",
            listOf(AlignedWord("ты", 0.0, .2), AlignedWord("что", .9, 1.2), AlignedWord("впереди", 1.2, Double.NaN)), 400.0, commands))
    }
    @Test fun unalignedUnknownOrMixedTextIsPreserved() {
        assertEquals(0, WakeTranscriptBoundary.dropCount("ты [unk] что впереди",
            listOf(AlignedWord("ты", 0.0, .2), AlignedWord("что", .9, 1.2), AlignedWord("впереди", 1.2, 1.5)), 400.0, commands))
        assertEquals(0, drop("ты", rest = "что впереди начать"))
        assertEquals(0, drop("ты", rest = "[unk]"))
    }
    @Test fun commandWordsBeforeBoundaryAreNotClipped() {
        assertEquals(0, drop("начать", rest = "что впереди"))
        assertEquals(0, WakeTranscriptBoundary.dropCount("что впереди",
            listOf(AlignedWord("что", .1, .3), AlignedWord("впереди", .3, .8)), 400.0, commands))
    }
    @Test fun tailOnlyEndpointWaitsForCommandButKeepsNegation() {
        assertTrue(WakeTranscriptBoundary.tailOnly("ты", listOf(AlignedWord("ты", 0.0, .3)), 400.0))
        assertFalse(WakeTranscriptBoundary.tailOnly("не", listOf(AlignedWord("не", 0.0, .3)), 400.0))
        assertFalse(WakeTranscriptBoundary.tailOnly("ты", listOf(AlignedWord("ты", .5, .8)), 400.0))
    }
}
