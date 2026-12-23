package kz.navisense.app

import android.content.res.AssetManager
import ai.onnxruntime.OnnxTensor
import ai.onnxruntime.OrtEnvironment
import ai.onnxruntime.OrtSession
import org.json.JSONObject
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.nio.FloatBuffer
import java.security.MessageDigest

/** Streaming frontend port of openWakeWord 0.6.0 AudioFeatures (Apache-2.0).
 * https://github.com/dscripka/openWakeWord/blob/v0.6.0/openwakeword/utils.py
 * Unscaled signed PCM, 480-sample overlap, mel / 10 + 2, 76 mel rows,
 * 8 new rows per hop, 16 x 96 embeddings. Only used on the audio worker.
 */
class OpenWakeWordEngine(assets: AssetManager) : AutoCloseable {
    private val env = OrtEnvironment.getEnvironment()
    private val sessions = mutableListOf<OrtSession>()
    private val tensors = mutableListOf<OnnxTensor>()
    private val raw = FloatArray(1760)
    private var hasOverlap = false
    private val mel = FloatArray(76 * 32) { 1f }
    private val features = FloatArray(16 * 96)
    private val gate = WakeActivationGate()
    private fun buffer(size: Int): FloatBuffer = ByteBuffer.allocateDirect(size * 4)
        .order(ByteOrder.nativeOrder()).asFloatBuffer()
    private val melFirst = buffer(1280)
    private val melInput = buffer(1760)
    private val embeddingInput = buffer(76 * 32)
    private val wakeInput = buffer(16 * 96)
    private lateinit var firstTensor: OnnxTensor
    private lateinit var melTensor: OnnxTensor
    private lateinit var embeddingTensor: OnnxTensor
    private lateinit var wakeTensor: OnnxTensor
    var lastEmbedding = FloatArray(96); private set
    var lastMel = FloatArray(0); private set
    var lastScore = 0f; private set
    val metadata: Map<String, Any>

    init {
        try {
            val config = JSONObject(assets.open("$ROOT/config.json").bufferedReader().use { it.readText() })
            val threshold = JSONObject(assets.open("$ROOT/threshold.json").bufferedReader().use { it.readText() })
            check(config.getString("selected_variant") == "synth-v2" && config.getInt("selected_epoch") == 0)
            check(config.getJSONObject("runtime").getString("openwakeword") == "0.6.0")
            val stream = config.getJSONObject("stream")
            for ((key, expected) in mapOf("sample_rate" to 16000, "hop_samples" to 1280,
                "warmup_hops" to 30, "cooldown_hops" to 19)) check(stream.getInt(key) == expected)
            check(stream.getString("pcm") == "PCM16 mono" && stream.getString("comparison") == ">=")
            check(threshold.getDouble("threshold") == .88)
            val hashes = config.getJSONObject("frontend_sha256")
            val names = listOf("melspectrogram.onnx", "embedding_model.onnx", "hey_navi.onnx")
            val verified = mutableMapOf<String, String>()
            OrtSession.SessionOptions().use { options ->
                options.setIntraOpNumThreads(1); options.setInterOpNumThreads(1)
                for (name in names) {
                    val bytes = assets.open("$ROOT/$name").use { it.readBytes() }
                    val hash = MessageDigest.getInstance("SHA-256").digest(bytes)
                        .joinToString("") { "%02x".format(it.toInt() and 255) }
                    val expected = if (name == "hey_navi.onnx") config.getString("model_sha256") else hashes.getString(name)
                    check(hash == expected) { "SHA-256 не совпадает: $name" }
                    verified[name] = hash
                    sessions.add(env.createSession(bytes, options))
                }
            }
            fun tensor(data: FloatBuffer, shape: LongArray): OnnxTensor =
                OnnxTensor.createTensor(env, data, shape).also { tensors.add(it) }
            firstTensor = tensor(melFirst, longArrayOf(1, 1280))
            melTensor = tensor(melInput, longArrayOf(1, 1760))
            embeddingTensor = tensor(embeddingInput, longArrayOf(1, 76, 32, 1))
            wakeTensor = tensor(wakeInput, longArrayOf(1, 16, 96))
            metadata = mapOf("sha256" to verified, "variant" to "synth-v2", "epoch" to 0,
                "threshold" to .88, "frontend" to "openwakeword-0.6.0", "sessions" to 3)
            reset()
        } catch (error: Throwable) { close(); throw error }
    }

    fun reset(isCurrent: () -> Boolean = { true }) {
        hasOverlap = false; raw.fill(0f); mel.fill(1f); features.fill(0f)
        // The upstream random feature history is entirely displaced by these hops.
        val silence = ShortArray(1280)
        repeat(30) {
            check(isCurrent()) { "Wake warm-up cancelled" }
            process(silence, suppress = true)
        }
    }

    private fun infer(session: OrtSession, tensor: OnnxTensor): FloatArray {
        session.run(mapOf(session.inputNames.single() to tensor)).use { result ->
            val output = (result[0] as OnnxTensor).floatBuffer
            return FloatArray(output.remaining()).also { output.get(it) }
        }
    }

    fun process(pcm: ShortArray, suppress: Boolean = false): Boolean {
        require(pcm.size == 1280)
        val overlap = if (hasOverlap) 480 else 0
        for (i in pcm.indices) raw[overlap + i] = pcm[i].toFloat()
        val input = if (hasOverlap) melInput else melFirst
        input.clear(); input.put(raw, 0, 1280 + overlap); input.rewind()
        val nextMel = infer(sessions[0], if (hasOverlap) melTensor else firstTensor)
        check(nextMel.size == (if (hasOverlap) 8 else 5) * 32) { "Unexpected mel shape" }
        for (i in nextMel.indices) nextMel[i] = nextMel[i] / 10f + 2f
        lastMel = nextMel
        System.arraycopy(mel, nextMel.size, mel, 0, mel.size - nextMel.size)
        System.arraycopy(nextMel, 0, mel, mel.size - nextMel.size, nextMel.size)
        System.arraycopy(raw, overlap + 800, raw, 0, 480)
        hasOverlap = true
        embeddingInput.clear(); embeddingInput.put(mel); embeddingInput.rewind()
        val embedding = infer(sessions[1], embeddingTensor)
        check(embedding.size == 96) { "Unexpected embedding shape" }
        lastEmbedding = embedding
        System.arraycopy(features, 96, features, 0, features.size - 96)
        System.arraycopy(embedding, 0, features, features.size - 96, 96)
        wakeInput.clear(); wakeInput.put(features); wakeInput.rewind()
        val score = infer(sessions[2], wakeTensor)
        check(score.size == 1 && score[0].isFinite()) { "Unexpected wake score" }
        lastScore = score[0]
        return gate.accept(lastScore, suppress)
    }

    override fun close() {
        tensors.forEach { runCatching { it.close() } }; tensors.clear()
        sessions.forEach { runCatching { it.close() } }; sessions.clear()
    }
    companion object { const val ROOT = "flutter_assets/assets/models/openwakeword" }
}
