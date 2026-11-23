package com.example.camera

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class VoskFinalsTest {
    private val commands = setOf("что впереди", "опиши окружение", "начать")
    private fun hypothesis(text: String, firstStart: Double = .0, firstEnd: Double = .3): JSONObject {
        val words = JSONArray()
        text.split(" ").forEachIndexed { i, word ->
            words.put(JSONObject().put("word", word).put("start", if (i == 0) firstStart else .9 + (i - 1)*.3)
                .put("end", if (i == 0) firstEnd else 1.2 + (i - 1)*.3))
        }
        return JSONObject().put("text", text).put("result", words)
    }
    private fun segment(vararg hypotheses: JSONObject): String =
        JSONObject().put("alternatives", JSONArray(hypotheses.toList())).toString()
    @Test fun cleansEachAlignedAlternativeWithoutPromotingAnotherHypothesis() {
        val raw = segment(hypothesis("вы что впереди"), hypothesis("что впереди", .9, 1.2), hypothesis("ты что впереди"))
        val result = JSONObject(VoskFinals.merge(listOf(raw), 400.0, commands))
        assertEquals("что впереди", result.getString("text"))
        assertEquals(2, result.getJSONArray("result").length())
        val alternatives = result.getJSONArray("alternatives")
        assertEquals(1, alternatives.length())
        assertEquals("что впереди", alternatives.getJSONObject(0).getString("text"))
    }
    @Test fun negatedAlternativeRemainsAndCanStillVetoThePrimary() {
        val raw = segment(hypothesis("ты начать"), hypothesis("ты не начать"))
        val result = JSONObject(VoskFinals.merge(listOf(raw), 400.0, commands))
        assertEquals("начать", result.getString("text"))
        assertEquals("ты не начать", result.getJSONArray("alternatives").getJSONObject(1).getString("text"))
    }
    @Test fun primaryNegationIsNeverReplacedByLowerPositiveCommand() {
        val raw = segment(hypothesis("ты не начать"), hypothesis("ты начать"))
        val result = JSONObject(VoskFinals.merge(listOf(raw), 400.0, commands))
        assertEquals("ты не начать", result.getString("text"))
    }
    @Test fun standaloneWakeTailEndpointCanBeJoinedToLaterCommand() {
        val prefix = segment(hypothesis("ты"))
        assertTrue(VoskFinals.tailOnly(VoskFinals.merge(listOf(prefix)), 400.0))
        val command = JSONObject().put("text", "опиши окружение").put("result", JSONArray()
            .put(JSONObject().put("word", "опиши").put("start", .99).put("end", 1.44))
            .put(JSONObject().put("word", "окружение").put("start", 1.44).put("end", 1.98)))
        assertEquals("опиши окружение", VoskFinals.text(VoskFinals.merge(listOf(prefix, segment(command)), 400.0, commands)))
    }
    @Test fun missingAlignmentAndManualAudioAreUntouched() {
        val unaligned = segment(JSONObject().put("text", "ты что впереди"))
        assertEquals("ты что впереди", VoskFinals.text(VoskFinals.merge(listOf(unaligned), 400.0, commands)))
        val aligned = segment(hypothesis("ты что впереди"))
        assertEquals("ты что впереди", VoskFinals.text(VoskFinals.merge(listOf(aligned))))
    }
}
