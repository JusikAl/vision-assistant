package kz.navisense.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class FreeSpeechTest {
    private val commands = VoskBridge.COMMAND_PHRASES
    private val navigation = VoskBridge.NAVIGATION_PHRASES

    private fun wanted(text: String, frames: Int = 40) =
        FreeSpeech.wanted(text, frames, commands, navigation)

    @Test fun navigationPhrasesAreTheSearchesAndVedi() {
        assertTrue("веди" in navigation)
        assertTrue("найди ближайший магазин" in navigation)
        assertTrue("где ближайшая аптека" in navigation)
        assertEquals(9, navigation.size)
    }

    @Test fun unknownAndNavigationResultsAreDecodedAgain() {
        assertTrue(wanted("найди [unk]"))
        assertTrue(wanted(""))
        assertTrue(wanted("найди ближайший магнум"))
        assertTrue(wanted("веди"))
    }

    @Test fun otherCommandsAreNeverSecondGuessed() {
        for (command in listOf("стоп", "останови", "начать", "что впереди", "отмени маршрут", "прочитай")) {
            assertFalse(command, wanted(command))
        }
        assertFalse(wanted("стоп остановись"))
        assertTrue(wanted("стоп веди"))
    }

    @Test fun silenceIsNotDecodedAgain() {
        assertFalse(wanted("найди [unk]", frames = FreeSpeech.MIN_VOICED_FRAMES - 1))
    }
}
