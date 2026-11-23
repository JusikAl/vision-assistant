package com.example.camera

import org.json.JSONArray
import org.json.JSONObject

/** Combine final segments without dropping guards or promoting a lower hypothesis. */
internal object VoskFinals {
    fun best(raw: String): JSONObject {
        val value = JSONObject(raw)
        return value.optJSONArray("alternatives")?.optJSONObject(0) ?: value
    }

    fun text(raw: String): String = best(raw).optString("text").trim()

    private fun aligned(words: JSONArray): List<AlignedWord> = (0 until words.length()).map { i ->
        words.getJSONObject(i).let {
            AlignedWord(it.optString("word"), it.optDouble("start", Double.NaN), it.optDouble("end", Double.NaN))
        }
    }

    fun tailOnly(raw: String, preRollMs: Double): Boolean {
        val root = JSONObject(raw)
        val value = if (root.has("text")) root else best(raw)
        return WakeTranscriptBoundary.tailOnly(value.optString("text").trim(),
            aligned(value.optJSONArray("result") ?: JSONArray()), preRollMs)
    }

    fun merge(segments: List<String>, preRollMs: Double = 0.0,
              commands: Set<String> = emptySet()): String {
        val best = segments.map { best(it) }
        fun combine(parts: List<JSONObject>): Pair<String, JSONArray> {
            val text = parts.map { it.optString("text").trim() }.filter { it.isNotEmpty() }.joinToString(" ")
            val words = JSONArray()
            parts.forEach { value ->
                value.optJSONArray("result")?.let { result ->
                    for (i in 0 until result.length()) words.put(result.getJSONObject(i))
                }
            }
            val drop = WakeTranscriptBoundary.dropCount(text, aligned(words), preRollMs, commands)
            if (drop == 0) return text to words
            val kept = JSONArray()
            for (i in drop until words.length()) kept.put(words.getJSONObject(i))
            return (drop until words.length()).joinToString(" ") { words.getJSONObject(it).getString("word") } to kept
        }
        val primary = combine(best)
        // Substitute each alternative into the complete utterance, without choosing
        // a convenient command or inventing a combined confidence score.
        val alternatives = linkedSetOf<String>()
        segments.forEachIndexed { index, raw ->
            JSONObject(raw).optJSONArray("alternatives")?.let { values ->
                for (i in 0 until values.length()) {
                    val parts = best.toMutableList()
                    parts[index] = values.getJSONObject(i)
                    alternatives.add(combine(parts).first)
                }
            }
        }
        return JSONObject().put("text", primary.first).put("result", primary.second)
            .put("alternatives", JSONArray(alternatives.map { JSONObject().put("text", it) })).toString()
    }
}
