package com.example.camera

internal data class AlignedWord(val word: String, val start: Double, val end: Double)

/** Removes only observed wake-tail aliases wholly BEFORE the shared-audio boundary.
 * Never remove negation, a command word, unaligned text, or post-boundary speech.
 */
internal object WakeTranscriptBoundary {
    private val aliases = setOf("ты", "вы")
    private fun beforeBoundary(word: AlignedWord, preRollMs: Double): Boolean =
        preRollMs.isFinite() && preRollMs > 0 && word.word in aliases &&
        word.start.isFinite() && word.end.isFinite() && word.start >= 0 &&
        word.end > word.start && word.end <= preRollMs / 1000.0

    fun tailOnly(text: String, words: List<AlignedWord>, preRollMs: Double): Boolean =
        words.size == 1 && text.trim() == words[0].word && beforeBoundary(words[0], preRollMs)

    fun dropCount(text: String, words: List<AlignedWord>, preRollMs: Double,
                  commands: Set<String>): Int {
        if (words.size < 2 || text.trim() != words.joinToString(" ") { it.word } ||
            !beforeBoundary(words.first(), preRollMs)) return 0
        if (words.any { !it.start.isFinite() || !it.end.isFinite() || it.start < 0 || it.end <= it.start }) return 0
        val nextStart = words[1].start
        if (!nextStart.isFinite() || nextStart < preRollMs / 1000.0) return 0
        val remaining = words.drop(1).joinToString(" ") { it.word }
        return if (remaining in commands) 1 else 0
    }
}
