package kz.navisense.app

/**
 * When a command session's audio is decoded a second time without the grammar,
 * so that any place name can be heard ("найди кафе"), see VoskBridge.decodeFree.
 */
internal object FreeSpeech {
    /** Below this the Dart side drops the result anyway (VoskService). */
    const val MIN_VOICED_FRAMES = 8

    /**
     * Only after an unknown result or a navigation phrase. A safety or camera
     * command ("стоп", "начать") is never delayed or second-guessed.
     */
    fun wanted(primary: String, voicedFrames: Int, commands: Set<String>, navigation: Set<String>): Boolean {
        // "стоп остановись" is two commands: nothing to look up either.
        val said = if (primary in commands) listOf(primary) else primary.split(" ")
        return voicedFrames >= MIN_VOICED_FRAMES && said.any { it !in commands || it in navigation }
    }
}
