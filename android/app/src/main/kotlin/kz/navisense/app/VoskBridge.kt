package kz.navisense.app

import android.Manifest
import android.app.Activity
import android.content.pm.PackageManager
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
import android.os.Handler
import android.os.Looper
import android.os.Process
import android.os.SystemClock
import io.flutter.plugin.common.BinaryMessenger
import io.flutter.plugin.common.EventChannel
import io.flutter.plugin.common.MethodChannel
import org.json.JSONArray
import org.json.JSONObject
import org.vosk.Model
import org.vosk.Recognizer
import java.io.File
import java.io.ByteArrayOutputStream
import java.security.MessageDigest
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicLong

/** Single owner of model, recognizer and microphone. All Vosk calls run on worker. */
class VoskBridge(private val activity: Activity, messenger: BinaryMessenger) : AutoCloseable {
    private val channel = MethodChannel(messenger, "navigation/vosk")
    private val events = EventChannel(messenger, "navigation/vosk/events")
    private val main = Handler(Looper.getMainLooper())
    // Capture and decoding share this thread, so it must keep up with real
    // time. At THREAD_PRIORITY_LOWEST (nice 19) the CFS weight is ~1.5 % of a
    // nice-0 thread: with 4 busy YOLO threads the decoder fell behind, the
    // 200-320 ms AudioRecord buffer overran and words were lost. The thread
    // stays on the efficiency cores (no competition with YOLO on big cores);
    // only its weight on those cores is raised. Its own load is small.
    private val worker = Executors.newSingleThreadExecutor { task ->
        Thread({ Process.setThreadPriority(AUDIO_THREAD_PRIORITY); task.run() }, "vosk-audio")
    }
    private val epoch = AtomicLong(0)
    private val audioGate = Any()
    @Volatile private var microphoneOwned = false
    @Volatile private var stopped = false
    @Volatile private var closed = false
    private var sink: EventChannel.EventSink? = null
    private var model: Model? = null
    private var cpuPolicy: String? = null
    private var vocabulary: Map<String, Int> = emptyMap()
    private var active = false // main thread admission, includes queued start
    private var permission: (() -> Unit)? = null
    private var permissionResult: MethodChannel.Result? = null
    private val wakeEvents = EventChannel(messenger, "navigation/wake/events")
    private var wakeSink: EventChannel.EventSink? = null
    private var wakeEngine: OpenWakeWordEngine? = null
    @Volatile private var wakeRunning = false
    // Speech keeps the wake microphone instead of stopping it ("wakeMute"):
    // detections are dropped while TTS talks and for SPEECH_TAIL_MS after,
    // until its audio has left the model's ~2 s window. A warning then never
    // waits for AudioRecord to close, and no restart/warm-up follows it.
    // All three are guarded by audioGate. wakeDetecting: the loop is
    // recording and scoring, not handing audio to a command.
    private var wakeDetecting = false
    private var wakeMuted = false
    private var wakeUnmutedAt = 0L
    private var pendingCommand: Triple<Int, MethodChannel.Result, Boolean>? = null

    init {
        wakeEvents.setStreamHandler(object : EventChannel.StreamHandler {
            override fun onListen(arguments: Any?, eventSink: EventChannel.EventSink) { wakeSink = eventSink }
            override fun onCancel(arguments: Any?) { wakeSink = null; cancel() }
        })
        events.setStreamHandler(object : EventChannel.StreamHandler {
            override fun onListen(arguments: Any?, eventSink: EventChannel.EventSink) { sink = eventSink }
            override fun onCancel(arguments: Any?) { sink = null; cancel() }
        })
        channel.setMethodCallHandler { call, result ->
            if (closed) { result.error("disposed", "Vosk disposed", null); return@setMethodCallHandler }
            when (call.method) {
                "wakeInitialize" -> worker.execute {
                    try {
                        initialize()
                        val metadata = loadedWakeEngine().metadata
                        main.post { result.success(metadata) }
                    } catch (e: Throwable) { main.post { result.error("wake_model", "Не удалось загрузить Эй, Нави: ${e.message}", null) } }
                }
                "wakeStart" -> {
                    if (active) { result.error("busy", "Микрофон уже используется", null); return@setMethodCallHandler }
                    active = true; stopped = false
                    val token = epoch.incrementAndGet()
                    val begin = { worker.execute { listenForWake(token, result) }; Unit }
                    if (activity.checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) begin()
                    else {
                        permission = begin; permissionResult = result
                        activity.requestPermissions(arrayOf(Manifest.permission.RECORD_AUDIO), PERMISSION_REQUEST)
                    }
                }
                // True when the running listener took the mute (or is still
                // listening after an unmute); false: stop/start it as before.
                "wakeMute" -> {
                    val muted = call.argument<Boolean>("muted") == true
                    val applied = synchronized(audioGate) {
                        if (muted) {
                            if (wakeDetecting && pendingCommand == null) wakeMuted = true
                            wakeMuted
                        } else {
                            if (wakeMuted) { wakeMuted = false; wakeUnmutedAt = SystemClock.elapsedRealtime() }
                            wakeDetecting
                        }
                    }
                    result.success(applied)
                }
                "wakeStop" -> {
                    val needsRelease = cancel()
                    // Model loading/warm-up owns no microphone. Safety speech
                    // must not wait behind ONNX work that cannot record it.
                    if (needsRelease) worker.execute { main.post { result.success(null) } }
                    else result.success(null)
                }
                // Explicit diagnostics only: supplied PCM, never microphone recordings.
                "wakeReplay" -> worker.execute {
                    try {
                        val pcm = call.argument<ByteArray>("pcm") ?: error("PCM required")
                        check(pcm.size <= 16000 * 2 * 30 && pcm.size % 2 == 0)
                        val engine = loadedWakeEngine()
                        engine.reset()
                        val scores = mutableListOf<Double>()
                        val embeddings = mutableListOf<List<Double>>()
                        val mels = mutableListOf<List<Double>>()
                        val hits = mutableListOf<Int>()
                        val framer = WakePcmFramer()
                        val sizes = listOf(1, 511, 4097, 19, 2560, 777)
                        var offset = 0; var chunk = 0
                        while (offset < pcm.size) {
                            val count = minOf(sizes[chunk++ % sizes.size], pcm.size - offset)
                            framer.accept(pcm.copyOfRange(offset, offset + count)) { block ->
                                if (engine.process(block)) hits.add(scores.size)
                                scores.add(engine.lastScore.toDouble())
                                embeddings.add(engine.lastEmbedding.map { it.toDouble() })
                                mels.add(engine.lastMel.map { it.toDouble() })
                            }
                            offset += count
                        }
                        val decoded = if (call.argument<Boolean>("decode_after_wake") == true && hits.isNotEmpty()) {
                            val start = maxOf(0, (hits.first() + 1) * 2560 - 10240)
                            replay(pcm.copyOfRange(start, minOf(pcm.size, start + MAX_BYTES)), ENDPOINT_END_S, GRAMMAR_ID)
                        } else null
                        val payload = engine.metadata + mapOf("scores" to scores, "embeddings" to embeddings,
                            "mels" to mels, "activations" to hits, "chunk_sizes" to sizes,
                            "handoff_decode" to decoded)
                        main.post { result.success(payload) }
                    } catch (e: Throwable) { main.post { result.error("wake_replay", e.message, null) } }
                }
                "logAction" -> {
                    if (call.argument<Boolean>("diagnostic_capture") != true) {
                        result.success(null); return@setMethodCallHandler
                    }
                    val payload = JSONObject(call.arguments as Map<*, *>).toString()
                    worker.execute { appendEvidence(payload); main.post { result.success(null) } }
                }
                "saveReport" -> {
                    val json = call.argument<String>("json") ?: "[]"
                    val name = call.argument<String>("name") ?: "vosk-acceptance.json"
                    if (!name.matches(Regex("vosk[-a-z0-9]*\\.json"))) {
                        result.error("report", "Invalid report name", null); return@setMethodCallHandler
                    }
                    worker.execute {
                        try {
                            val target = File(activity.getExternalFilesDir(null), name)
                            target.writeText(json)
                            main.post { result.success(target.absolutePath) }
                        } catch (e: Throwable) { main.post { result.error("report", e.message, null) } }
                    }
                }
                "initialize" -> worker.execute {
                    try { val info = initialize(); main.post { result.success(info) } }
                    catch (e: Throwable) { main.post { result.error("model", e.message, null) } }
                }
                "replay" -> {
                    val pcm = call.argument<ByteArray>("pcm")
                    val endSeconds = call.argument<Number>("endpoint_end_s")?.toFloat()
                    val grammarId = call.argument<String>("grammar_id") ?: GRAMMAR_ID
                    if (pcm == null || pcm.isEmpty() || pcm.size > MAX_BYTES || pcm.size % 2 != 0 ||
                        (endSeconds != null && (!endSeconds.isFinite() || endSeconds !in 0.3f..2f)) ||
                        grammarId !in listOf(GRAMMAR_ID, "v1-commands")) {
                        result.error("replay", "Expected <=6s PCM16/16000/mono and supported endpoint/grammar", null)
                        return@setMethodCallHandler
                    }
                    worker.execute {
                        try { val report = replay(pcm, endSeconds, grammarId); main.post { result.success(report) } }
                        catch (e: Throwable) { main.post { result.error("replay", e.message, null) } }
                    }
                }
                "start" -> {
                    if (wakeRunning) {
                        val admitted = synchronized(audioGate) {
                            if (!wakeRunning) false
                            else {
                                if (pendingCommand != null) result.error("busy", "Команда уже ожидает распознавания", null)
                                else pendingCommand = Triple(call.argument<Int>("session") ?: 0, result,
                                    call.argument<Boolean>("diagnostic_capture") == true)
                                true
                            }
                        }
                        if (admitted) return@setMethodCallHandler
                    }
                    if (active) { result.error("busy", "Microphone session already active", null); return@setMethodCallHandler }
                    val session = call.argument<Int>("session") ?: 0
                    val capture = call.argument<Boolean>("diagnostic_capture") == true
                    active = true
                    stopped = false
                    val token = epoch.incrementAndGet()
                    val begin = {
                        worker.execute { recognize(session, token, result, capture) }
                        Unit
                    }
                    if (activity.checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) begin()
                    else {
                        permission = begin
                        permissionResult = result
                        activity.requestPermissions(arrayOf(Manifest.permission.RECORD_AUDIO), PERMISSION_REQUEST)
                    }
                }
                "stop" -> { stopped = true; worker.execute { main.post { result.success(null) } } }
                "cancel" -> {
                    val needsRelease = cancel()
                    if (needsRelease) worker.execute { main.post { result.success(null) } }
                    else result.success(null)
                }
                "dispose" -> {
                    cancel()
                    worker.execute { model?.close(); model = null; main.post { result.success(null) } }
                }
                else -> result.notImplemented()
            }
        }
    }

    fun onPermissionResult(requestCode: Int, grants: IntArray): Boolean {
        if (requestCode != PERMISSION_REQUEST) return false
        val begin = permission
        val result = permissionResult
        permission = null; permissionResult = null
        if (begin != null && !closed && grants.firstOrNull() == PackageManager.PERMISSION_GRANTED) begin()
        else { active = false; result?.error("permission", "Нет разрешения на микрофон", null) }
        return true
    }

    private fun emit(token: Long, payload: Map<String, Any?>) {
        main.post { if (!closed && epoch.get() == token) sink?.success(payload) }
    }

    private fun appendEvidence(json: String) {
        // Text/timings only. Never persist microphone bytes in normal operation.
        runCatching {
            val target = File(activity.getExternalFilesDir(null), "vosk-events.jsonl")
            if (target.length() > 1048576) target.writeText("")
            target.appendText(json + "\n")
        }
    }

    private fun digest(file: File): String {
        val hash = MessageDigest.getInstance("SHA-256")
        file.inputStream().use { input ->
            val buffer = ByteArray(65536)
            while (true) { val count = input.read(buffer); if (count < 0) break; hash.update(buffer, 0, count) }
        }
        return hash.digest().joinToString("") { "%02x".format(it.toInt() and 255) }
    }

    private fun preferEfficiencyCores(): String {
        return runCatching {
            val libc = com.sun.jna.NativeLibrary.getInstance("c")
            val mask = com.sun.jna.Memory(128)
            mask.clear()
            check(libc.getFunction("sched_getaffinity").invokeInt(arrayOf(0, com.sun.jna.NativeLong(128), mask)) == 0)
            val allowed = (0 until 1024).filter { mask.getByte((it/8).toLong()).toInt() and (1 shl (it%8)) != 0 }
            val capacities = allowed.mapNotNull { cpu ->
                File("/sys/devices/system/cpu/cpu$cpu/cpu_capacity").readText().trim().toIntOrNull()?.let { cpu to it }
            }.toMap()
            check(capacities.size == allowed.size && capacities.isNotEmpty())
            val lowest = capacities.values.min()
            check(lowest < capacities.values.max())
            mask.clear()
            val efficient = allowed.filter { capacities[it] == lowest }
            for (cpu in efficient) {
                val offset = (cpu/8).toLong()
                mask.setByte(offset, (mask.getByte(offset).toInt() or (1 shl (cpu%8))).toByte())
            }
            val result = libc.getFunction("sched_setaffinity").invokeInt(arrayOf(0, com.sun.jna.NativeLong(128), mask))
            check(result == 0) { "sched_setaffinity=$result" }
            "efficiency_cores=$efficient priority=$AUDIO_THREAD_PRIORITY"
        }.getOrElse { "scheduler_default priority=$AUDIO_THREAD_PRIORITY reason=${it.message}" }
    }

    /**
     * Worker thread only. The engine loads three ONNX models and runs them 30
     * times, so it takes its turn with the text reader and the Vosk model.
     */
    private fun loadedWakeEngine(): OpenWakeWordEngine = wakeEngine
        ?: synchronized(NativeModelLock) { OpenWakeWordEngine(activity.assets) }.also { wakeEngine = it }

    private fun initialize(): Map<String, Any?> {
        val started = SystemClock.elapsedRealtimeNanos()
        if (cpuPolicy == null) cpuPolicy = preferEfficiencyCores()
        val reused = model != null
        if (!reused) {
            val manifest = JSONObject(activity.assets.open("$MODEL/manifest.json").bufferedReader().use { it.readText() })
            val entries = manifest.getJSONObject("files")
            val target = File(activity.filesDir, MODEL)
            fun valid(directory: File): Boolean = entries.keys().asSequence().all { name ->
                val file = File(directory, name)
                file.isFile && digest(file) == entries.getString(name)
            }
            if (!valid(target)) {
                val temporary = File(activity.filesDir, "$MODEL.partial")
                check(temporary.canonicalFile.parentFile == activity.filesDir.canonicalFile)
                temporary.deleteRecursively(); temporary.mkdirs()
                try {
                    entries.keys().forEach { name ->
                        val file = File(temporary, name)
                        check(file.canonicalPath.startsWith(temporary.canonicalPath + File.separator))
                        file.parentFile?.mkdirs()
                        activity.assets.open("$MODEL/$name").use { input -> file.outputStream().use { input.copyTo(it) } }
                    }
                    check(valid(temporary)) { "Vosk model integrity check failed" }
                    check(target.canonicalFile.parentFile == activity.filesDir.canonicalFile)
                    target.deleteRecursively()
                    check(temporary.renameTo(target)) { "Vosk model installation failed" }
                } finally { temporary.deleteRecursively() }
            }
            synchronized(NativeModelLock) {
                model = Model(target.absolutePath)
                val lookup = com.sun.jna.NativeLibrary.getInstance("vosk").getFunction("vosk_model_find_word")
                vocabulary = GRAMMAR.filter { it != "[unk]" }.flatMap { it.split(" ") }.distinct()
                    .associateWith { lookup.invokeInt(arrayOf(model!!.pointer, it)) }
            }
            val missing = vocabulary.filterValues { it < 0 }.keys
            if (missing.isNotEmpty()) {
                model?.close(); model = null
                error("Vosk grammar words missing: $missing")
            }
        }
        return mapOf("model" to MODEL, "load_ms" to (SystemClock.elapsedRealtimeNanos()-started)/1e6, "reused" to reused, "vocabulary_ids" to vocabulary, "cpu_policy" to cpuPolicy, "grammar_id" to GRAMMAR_ID)
    }

    private fun replay(pcm: ByteArray, endSeconds: Float?, grammarId: String): Map<String, Any?> {
        initialize()
        val started = SystemClock.elapsedRealtimeNanos()
        Recognizer(model!!, 16000f, JSONArray(if (grammarId == GRAMMAR_ID) GRAMMAR else PHRASES).toString()).use { recognizer ->
            recognizer.setWords(true)
            recognizer.setMaxAlternatives(3)
            // Vosk API parameters use seconds (confirmed against recognizer.cc).
            if (endSeconds != null) recognizer.setEndpointerDelays(3f, endSeconds, 6f)
            val segments = mutableListOf<String>()
            val endpoints = mutableListOf<Map<String, Any?>>()
            var offset = 0
            while (offset < pcm.size) {
                val count = minOf(6400, pcm.size-offset)
                if (recognizer.acceptWaveForm(pcm.copyOfRange(offset, offset+count), count)) {
                    val raw = recognizer.result
                    segments.add(raw)
                    endpoints.add(mapOf("audio_ms" to (offset+count)/32.0, "raw" to raw))
                }
                offset += count
            }
            val tail = recognizer.finalResult
            segments.add(tail)
            return mapOf("grammar_id" to grammarId, "endpoint_end_s" to endSeconds,
                "audio_ms" to pcm.size/32.0, "pcm_sha256" to MessageDigest.getInstance("SHA-256").digest(pcm).joinToString("") { "%02x".format(it.toInt() and 255) },
                "endpoints" to endpoints, "segments" to segments, "tail_raw" to tail,
                "raw" to VoskFinals.merge(segments), "native_compute_ms" to (SystemClock.elapsedRealtimeNanos()-started)/1e6)
        }
    }

    private fun recognize(session: Int, token: Long, startResult: MethodChannel.Result, capture: Boolean,
                          sharedAudio: AudioRecord? = null, preRoll: ByteArray = byteArrayOf()) {
        var audio: AudioRecord? = null
        var recognizer: Recognizer? = null
        var acknowledged = false
        try {
            initialize()
            check(epoch.get() == token && !closed) { "Session cancelled" }
            val minimum = AudioRecord.getMinBufferSize(16000, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
            check(minimum > 0) { "PCM16 16kHz mono unsupported" }
            synchronized(audioGate) {
                check(epoch.get() == token && !closed) { "Session cancelled before microphone acquisition" }
                microphoneOwned = true
            }
            audio = sharedAudio ?: AudioRecord.Builder().setAudioSource(MediaRecorder.AudioSource.VOICE_RECOGNITION)
                .setAudioFormat(AudioFormat.Builder().setSampleRate(16000).setChannelMask(AudioFormat.CHANNEL_IN_MONO)
                    .setEncoding(AudioFormat.ENCODING_PCM_16BIT).build())
                .setBufferSizeInBytes(maxOf(minimum * 2, AUDIO_BUFFER_BYTES)).build()
            check(audio.state == AudioRecord.STATE_INITIALIZED && audio.sampleRate == 16000 && audio.channelCount == 1 && audio.audioFormat == AudioFormat.ENCODING_PCM_16BIT)
            recognizer = Recognizer(model!!, 16000f, JSONArray(GRAMMAR).toString())
            recognizer.setWords(true)
            recognizer.setMaxAlternatives(3)
            recognizer.setEndpointerDelays(3f, ENDPOINT_END_S, 6f)
            val decoder = recognizer
            if (sharedAudio == null) audio.startRecording()
            check(audio.recordingState == AudioRecord.RECORDSTATE_RECORDING)
            acknowledged = true
            main.post { startResult.success(null) }
            emit(token, mapOf("session" to session, "type" to "listening"))
            val started = SystemClock.elapsedRealtimeNanos()
            val buffer = ByteArray(6400) // 200ms, matching Vosk streaming cadence; PCM16 LE
            var bytes = 0L
            var speechEndAudioMs: Double? = null
            var speechEndWall: Long? = null
            // When the first sample of `bytes` was recorded: the least delayed read
            // bounds it best. Only reported (test mode), never used for decisions.
            var audioZero = Long.MAX_VALUE
            var voicedFrames = 0
            var computeNs = 0L
            val segments = mutableListOf<String>()
            val endpoints = mutableListOf<Map<String, Any?>>()
            val captured = if (capture) ByteArrayOutputStream(MAX_BYTES) else null
            // Kept for a second, grammar-free decode of a place request (<= 6 s + pre-roll).
            val heard = ByteArrayOutputStream(MAX_BYTES + preRoll.size)
            var stopReason = "audio_limit"
            var lastPartial = ""
            fun accept(count: Int): Boolean {
                captured?.write(buffer, 0, count)
                check(count >= 0 && count % 2 == 0) { "AudioRecord error: $count" }
                heard.write(buffer, 0, count)
                bytes += count
                var energy = 0.0
                for (i in 0 until count step 2) {
                    val value = ((buffer[i].toInt() and 255) or (buffer[i+1].toInt() shl 8)).toShort().toDouble()/32768
                    energy += value * value
                }
                if (energy / (count/2) >= 0.000016) {
                    voicedFrames += maxOf(1, count/640) // equivalent 20ms units
                    speechEndAudioMs = bytes / 32.0
                    speechEndWall = SystemClock.elapsedRealtimeNanos()
                }
                val inference = SystemClock.elapsedRealtimeNanos()
                val endpoint = decoder.acceptWaveForm(buffer, count)
                computeNs += SystemClock.elapsedRealtimeNanos() - inference
                if (endpoint) {
                    val candidate = decoder.result
                    segments.add(candidate)
                    val merged = VoskFinals.merge(segments, preRoll.size / 32.0, COMMAND_PHRASES)
                    val text = VoskFinals.text(merged)
                    val incomplete = text.isNotBlank() && PHRASES.any { it.startsWith("$text ") }
                    val wakeTailOnly = VoskFinals.tailOnly(merged, preRoll.size / 32.0)
                    endpoints.add(mapOf("audio_ms" to bytes/32.0, "wall_ms" to (SystemClock.elapsedRealtimeNanos()-started)/1e6,
                        "raw" to candidate, "incomplete_phrase" to incomplete))
                    return text.isNotBlank() && !incomplete && !wakeTailOnly
                } else {
                    val partial = decoder.partialResult
                    if (partial != lastPartial) {
                        lastPartial = partial
                        emit(token, mapOf("session" to session, "type" to "partial", "raw" to partial))
                    }
                }
                return false
            }
            var preRollOffset = 0
            while (preRollOffset < preRoll.size) {
                val count = minOf(buffer.size, preRoll.size - preRollOffset)
                System.arraycopy(preRoll, preRollOffset, buffer, 0, count)
                accept(count); preRollOffset += count
            }
            while (epoch.get() == token && !closed && !stopped && bytes < MAX_BYTES) {
                val count = audio.read(buffer, 0, minOf(buffer.size, MAX_BYTES-bytes.toInt()), AudioRecord.READ_BLOCKING)
                check(count >= 0 && count % 2 == 0) { "AudioRecord error: $count" }
                if (count == 0) { Thread.sleep(5); continue }
                audioZero = minOf(audioZero, SystemClock.elapsedRealtimeNanos() - (bytes + count) * 31250)
                if (accept(count)) { stopReason = "endpoint"; break }
                val elapsed = (SystemClock.elapsedRealtimeNanos()-started)/1e6
                if (elapsed >= 6000) { stopReason = "wall_limit"; break }
                if (speechEndWall == null && elapsed >= 3000) { stopReason = "initial_silence"; break }
            }
            if (stopped) stopReason = "manual_stop"
            // Feed already-buffered PCM before finalResult. Bounded by AudioRecord's
            // actual capacity and the same six-second budget; never wait for new audio.
            var drained = 0
            val drainLimit = minOf(audio.bufferSizeInFrames * 2, MAX_BYTES-bytes.toInt())
            while (epoch.get() == token && !closed && drained < drainLimit) {
                val count = audio.read(buffer, 0, minOf(buffer.size, drainLimit-drained), AudioRecord.READ_NON_BLOCKING)
                check(count >= 0 && count % 2 == 0) { "AudioRecord drain error: $count" }
                if (count == 0) break
                accept(count)
                drained += count
            }
            if (sharedAudio == null) {
                audio.stop(); audio.release(); audio = null
                synchronized(audioGate) { microphoneOwned = false }
            }
            if (epoch.get() != token || closed) return
            emit(token, mapOf("session" to session, "type" to "processing"))
            val flush = SystemClock.elapsedRealtimeNanos()
            val tail = recognizer.finalResult // Always flush; an endpoint result is only one segment.
            segments.add(tail)
            val raw = VoskFinals.merge(segments, preRoll.size / 32.0, COMMAND_PHRASES)
            computeNs += SystemClock.elapsedRealtimeNanos()-flush
            val finished = SystemClock.elapsedRealtimeNanos()
            // The grammar knows only a few places. When the result may be a place
            // request, decode the same audio without it so any place name comes out.
            var freeText: String? = null
            var freeMs: Double? = null
            if (FreeSpeech.wanted(VoskFinals.text(raw), voicedFrames, COMMAND_PHRASES, NAVIGATION_PHRASES)
                && epoch.get() == token && !closed) {
                val began = SystemClock.elapsedRealtimeNanos()
                freeText = runCatching { decodeFree(heard.toByteArray()) }.getOrNull()
                freeMs = (SystemClock.elapsedRealtimeNanos() - began) / 1e6
            }
            val words = JSONObject(raw).optJSONArray("result")
            var alignedEndMs: Double? = null
            if (words != null) for (i in 0 until words.length()) {
                val end = words.getJSONObject(i).optDouble("end", Double.NaN)*1000
                if (end.isFinite() && end >= 0 && end <= bytes/32.0) alignedEndMs = maxOf(alignedEndMs ?: 0.0, end)
            }
            // SystemClock.elapsedRealtime() of the end of the phrase: the last recognised
            // word, or the last loud block when nothing was recognised.
            val commandEnd = alignedEndMs?.takeIf { audioZero != Long.MAX_VALUE }?.let { (audioZero / 1e6 + it).toLong() }
                ?: speechEndWall?.let { it / 1_000_000 }
            val capturePath = captured?.let {
                val directory = File(activity.getExternalFilesDir(null), "vosk72-audio").apply { mkdirs() }
                File(directory, "${System.currentTimeMillis()}-$session.pcm").apply { writeBytes(it.toByteArray()) }.absolutePath
            }
            val payload = mapOf("session" to session, "type" to "final", "raw" to raw,
                "model" to MODEL, "grammar_id" to GRAMMAR_ID, "endpoint_end_s" to ENDPOINT_END_S,
                "segments" to segments, "endpoints" to endpoints, "tail_raw" to tail,
                "stop_reason" to stopReason, "drained_bytes" to drained, "capture_path" to capturePath,
                "audio_block_ms" to 200, "pre_roll_ms" to preRoll.size/32.0,
                "shared_microphone" to (sharedAudio != null), "cpu_policy" to cpuPolicy, "audio_ms" to bytes/32.0, "voiced_frames" to voicedFrames,
                "speech_end_audio_ms" to speechEndAudioMs,
                "after_speech_ms" to alignedEndMs?.let { (finished-started)/1e6-it },
                "speech_end_model_ms" to alignedEndMs,
                "energy_after_speech_ms" to speechEndWall?.let { (finished-it)/1e6 },
                "latency_method" to "Vosk final word alignment relative to recording start; endpoint included; estimate, not external acoustic ground truth",
                "native_compute_ms" to computeNs/1e6, "total_ms" to (finished-started)/1e6,
                "free_text" to freeText, "free_ms" to freeMs,
                "command_end_elapsed_ms" to commandEnd, "final_elapsed_ms" to finished / 1_000_000)
            recognizer.close(); recognizer = null
            // Clear admission before delivering final; no new audio starts until this worker returns.
            main.post { if (epoch.get() == token) active = false }
            if (capture) appendEvidence(JSONObject(payload + mapOf("wall_time_ms" to System.currentTimeMillis())).toString())
            emit(token, payload)
        } catch (e: Throwable) {
            if (!acknowledged) main.post { startResult.error("audio", e.message, null) }
            emit(token, mapOf("session" to session, "type" to "error", "message" to (e.message ?: "Vosk error")))
        } finally {
            if (sharedAudio == null) {
                runCatching { audio?.stop() }; audio?.release()
                synchronized(audioGate) { microphoneOwned = false }
            }
            recognizer?.close()
            main.post { if (epoch.get() == token) active = false }
        }
    }

    /** [pcm] (PCM16/16 kHz/mono) decoded without a grammar: the full model vocabulary. */
    private fun decodeFree(pcm: ByteArray): String = Recognizer(model!!, 16000f).use { decoder ->
        val parts = mutableListOf<String>()
        var offset = 0
        while (offset < pcm.size) {
            val count = minOf(6400, pcm.size - offset)
            if (decoder.acceptWaveForm(pcm.copyOfRange(offset, offset + count), count)) {
                parts.add(VoskFinals.text(decoder.result))
            }
            offset += count
        }
        parts.add(VoskFinals.text(decoder.finalResult))
        parts.filter { it.isNotBlank() }.joinToString(" ")
    }

    fun cancel(): Boolean {
        if (worker.isShutdown) return false
        val cancellation = synchronized(audioGate) {
            stopped = true
            epoch.incrementAndGet() to microphoneOwned
        }
        val cancelled = cancellation.first
        val ownsAudio = cancellation.second
        permission = null
        permissionResult?.error("cancelled", "Session cancelled", null)
        permissionResult = null
        synchronized(audioGate) {
            pendingCommand?.second?.error("cancelled", "Команда отменена", null)
            pendingCommand = null
        }
        // Queued behind the read loop: new sessions cannot overlap microphone cleanup.
        if (!ownsAudio) active = false
        else worker.execute { main.post { if (epoch.get() == cancelled) active = false } }
        return ownsAudio
    }

    override fun close() {
        if (closed) return
        closed = true; cancel()
        channel.setMethodCallHandler(null); events.setStreamHandler(null); sink = null
        wakeEvents.setStreamHandler(null); wakeSink = null
        worker.execute { model?.close(); model = null; wakeEngine?.close(); wakeEngine = null }
        worker.shutdown()
    }

    private fun wakeEmit(token: Long, payload: Map<String, Any?>) {
        main.post { if (!closed && epoch.get() == token) wakeSink?.success(payload) }
    }

    private fun listenForWake(token: Long, result: MethodChannel.Result) {
        var audio: AudioRecord? = null
        var acknowledged = false
        try {
            initialize()
            val engine = loadedWakeEngine()
            engine.reset { epoch.get() == token && !closed }
            check(epoch.get() == token && !closed) { "Wake session cancelled" }
            val minimum = AudioRecord.getMinBufferSize(16000, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
            check(minimum > 0) { "PCM16 16000 mono unsupported" }
            synchronized(audioGate) {
                check(epoch.get() == token && !closed)
                microphoneOwned = true; wakeRunning = true
            }
            audio = AudioRecord.Builder().setAudioSource(MediaRecorder.AudioSource.VOICE_RECOGNITION)
                .setAudioFormat(AudioFormat.Builder().setSampleRate(16000).setChannelMask(AudioFormat.CHANNEL_IN_MONO)
                    .setEncoding(AudioFormat.ENCODING_PCM_16BIT).build())
                .setBufferSizeInBytes(maxOf(minimum * 2, AUDIO_BUFFER_BYTES)).build()
            check(audio.state == AudioRecord.STATE_INITIALIZED && audio.sampleRate == 16000 && audio.channelCount == 1)
            audio.startRecording()
            check(audio.recordingState == AudioRecord.RECORDSTATE_RECORDING)
            synchronized(audioGate) { wakeDetecting = true; wakeMuted = false; wakeUnmutedAt = 0L }
            acknowledged = true
            main.post { result.success(null) }
            wakeEmit(token, mapOf("type" to "listening"))
            val framer = WakePcmFramer()
            val buffer = ByteArray(2560)
            val history = java.util.ArrayDeque<Byte>()
            val handoff = ByteArrayOutputStream(64000)
            var triggeredAt = 0L
            var hops = 0
            var peakScore = 0f
            var peakRms = 0.0
            while (epoch.get() == token && !closed && !stopped) {
                val count = audio.read(buffer, 0, buffer.size, AudioRecord.READ_BLOCKING)
                check(count > 0) { "Ошибка микрофона AudioRecord: $count" }
                if (triggeredAt == 0L) {
                    for (i in 0 until count) {
                        history.addLast(buffer[i])
                        if (history.size > 10240) history.removeFirst() // 320 ms pre-roll
                    }
                    framer.accept(buffer, count) { block ->
                        val started = SystemClock.elapsedRealtimeNanos()
                        val speech = synchronized(audioGate) {
                            wakeMuted || SystemClock.elapsedRealtime() - wakeUnmutedAt < SPEECH_TAIL_MS
                        }
                        val scored = engine.process(block, suppress = triggeredAt != 0L || speech)
                        // A mute that arrived during this hop's inference wins.
                        val hit = scored && synchronized(audioGate) {
                            if (wakeMuted) false else { wakeDetecting = false; true }
                        }
                        peakScore = maxOf(peakScore, engine.lastScore)
                        var energy = 0.0
                        for (sample in block) { val value = sample.toDouble() / 32768.0; energy += value * value }
                        peakRms = maxOf(peakRms, kotlin.math.sqrt(energy / block.size))
                        hops++
                        if (hops % 12 == 0) {
                            wakeEmit(token, mapOf("type" to "metrics", "peak_score" to peakScore.toDouble(),
                                "rms" to peakRms, "inference_ms" to (SystemClock.elapsedRealtimeNanos() - started)/1e6))
                            peakScore = 0f; peakRms = 0.0
                        }
                        if (hit) {
                            triggeredAt = SystemClock.elapsedRealtime()
                            history.forEach { handoff.write(it.toInt()) }
                            wakeEmit(token, mapOf("type" to "detected", "score" to engine.lastScore.toDouble(),
                                "elapsed_ms" to triggeredAt))
                        }
                    }
                } else {
                    check(handoff.size() + count <= 64000) { "Wake handoff overflow" }
                    handoff.write(buffer, 0, count)
                }
                val command = synchronized(audioGate) {
                    pendingCommand.also { if (it != null) wakeDetecting = false; pendingCommand = null }
                }
                if (command != null) {
                    recognize(command.first, token, command.second, command.third, audio,
                        if (triggeredAt != 0L) handoff.toByteArray() else byteArrayOf())
                    break
                }
                if (triggeredAt != 0L && SystemClock.elapsedRealtime() - triggeredAt > 1500) {
                    error("Vosk не принял аудио после ключевой фразы")
                }
            }
        } catch (error: Throwable) {
            if (!acknowledged) main.post { result.error("wake_audio", error.message, null) }
            wakeEmit(token, mapOf("type" to "error", "message" to error.message))
        } finally {
            runCatching { audio?.stop() }; audio?.release()
            val abandoned = synchronized(audioGate) {
                microphoneOwned = false; wakeRunning = false
                wakeDetecting = false; wakeMuted = false
                pendingCommand.also { pendingCommand = null }
            }
            if (abandoned != null) main.post {
                abandoned.second.error("audio", "Передача команды прервана. Повторите попытку.", null)
            }
            main.post { if (epoch.get() == token) active = false }
        }
    }

    companion object {
        const val PERMISSION_REQUEST = 907
        const val MODEL = "vosk-model-small-ru-0.22"
        const val GRAMMAR_ID = "v2-context-guards"
        const val MAX_BYTES = 192000
        const val ENDPOINT_END_S = 0.9f
        /** 2 s of PCM16/16 kHz: a scheduling stall below this loses no audio. */
        const val AUDIO_BUFFER_BYTES = 64000
        const val AUDIO_THREAD_PRIORITY = Process.THREAD_PRIORITY_AUDIO
        /** 16 embeddings (15 hops) of 76 mel rows (~0.76 s): the score sees ~2 s. */
        const val SPEECH_TAIL_MS = 2000L
        val PHRASES = listOf("начать", "начни", "запусти", "закончить", "останови", "стоп",
            "остановить", "остановись", "остановитесь", "стой", "хватит", "повтори", "помощь",
            "что впереди", "что передо мной", "опиши окружение", "опиши обстановку", "что вокруг",
            // Navigation (lib/services/navigation/place_category.dart). Every word is in the
            // model vocabulary; no phrase starts with another command ("стоп ...").
            "найди ближайший магнум", "где ближайший магнум", "найди ближайшую аптеку", "где ближайшая аптека",
            "найди ближайшую остановку", "где ближайшая остановка", "найди ближайший магазин", "где ближайший магазин",
            "веди", "отмени маршрут", "закончи маршрут",
            "сколько до препятствия", "как далеко", "какое расстояние",
            "прочитай", "прочти", "что написано", "какой автобус", "номер автобуса", "[unk]")
        val COMMAND_PHRASES = PHRASES.filter { it != "[unk]" }.toSet()
        /** Results that may name a place: free speech can replace these (FreeSpeech). */
        val NAVIGATION_PHRASES = COMMAND_PHRASES.filter {
            it.startsWith("найди ") || it.startsWith("где ") || it == "веди"
        }.toSet()
        // Preserve negation/question context instead of projecting it onto a command.
        // These phrases are recognisable but NEVER routable actions.
        val REJECTIONS = listOf("не", "нет", "как", "почему", "когда", "надо", "нужно", "можно",
            "это", "я", "мы", "ты", "вы", "он", "она", "они", "не начинай", "не начинать",
            "не останавливай", "не останавливать", "не надо", "как начать", "как остановить")
        val GRAMMAR = PHRASES + REJECTIONS
    }
}
