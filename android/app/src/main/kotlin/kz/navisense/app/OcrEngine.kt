package kz.navisense.app

import ai.onnxruntime.OnnxTensor
import ai.onnxruntime.OrtEnvironment
import ai.onnxruntime.OrtSession
import android.content.Context
import android.content.res.AssetManager
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import io.flutter.plugin.common.BinaryMessenger
import io.flutter.plugin.common.MethodChannel
import java.nio.FloatBuffer
import java.util.ArrayDeque
import java.util.concurrent.Executors
import kotlin.math.ceil
import kotlin.math.max
import kotlin.math.min
import kotlin.math.roundToInt

/** A text box in model-input pixels. */
data class OcrBox(val left: Float, val top: Float, val right: Float, val bottom: Float)

/**
 * PaddleOCR post-processing without OpenCV: DB connected components with
 * axis-aligned boxes (signs and bus plates are close to horizontal) and greedy
 * CTC decoding. Mirrors the reference script used to validate the ONNX export.
 */
object OcrMath {
    const val DET_LIMIT = 960
    const val REC_HEIGHT = 48
    const val REC_MAX_WIDTH = 3200

    /** Detector input size: long side <= [DET_LIMIT], both multiples of 32. */
    fun detSize(width: Int, height: Int): Pair<Int, Int> {
        val scale = min(1.0, DET_LIMIT.toDouble() / max(width, height))
        fun round32(v: Double) = max(32, (v / 32).roundToInt() * 32)
        return round32(width * scale) to round32(height * scale)
    }

    fun recWidth(width: Int, height: Int): Int =
        (REC_HEIGHT.toDouble() * width / height).roundToInt().coerceIn(8, REC_MAX_WIDTH)

    /** DBPostProcess: thresh 0.3, box_thresh 0.6, unclip_ratio 1.5. */
    fun boxes(
        prob: FloatArray,
        width: Int,
        height: Int,
        thresh: Float = 0.3f,
        boxThresh: Float = 0.6f,
        unclip: Float = 1.5f,
        minSize: Int = 3,
        maxBoxes: Int = 100,
    ): List<OcrBox> {
        require(prob.size >= width * height)
        val seen = BooleanArray(width * height)
        val queue = ArrayDeque<Int>()
        val out = mutableListOf<OcrBox>()
        for (start in 0 until width * height) {
            if (seen[start] || prob[start] <= thresh) continue
            seen[start] = true
            queue.add(start)
            var x1 = width; var y1 = height; var x2 = 0; var y2 = 0
            var count = 0; var total = 0.0
            while (queue.isNotEmpty()) {
                val i = queue.poll()!!
                val x = i % width; val y = i / width
                count++; total += prob[i]
                if (x < x1) x1 = x; if (x > x2) x2 = x
                if (y < y1) y1 = y; if (y > y2) y2 = y
                fun visit(n: Int) {
                    if (!seen[n] && prob[n] > thresh) { seen[n] = true; queue.add(n) }
                }
                if (y + 1 < height) visit(i + width)
                if (y > 0) visit(i - width)
                if (x + 1 < width) visit(i + 1)
                if (x > 0) visit(i - 1)
            }
            val bw = x2 + 1 - x1; val bh = y2 + 1 - y1
            if (min(bw, bh) < minSize || total / count < boxThresh) continue
            val d = bw * bh * unclip / (2f * (bw + bh))
            out.add(OcrBox(max(0f, x1 - d), max(0f, y1 - d),
                min(width.toFloat(), x2 + 1 + d), min(height.toFloat(), y2 + 1 + d)))
            if (out.size >= maxBoxes) break
        }
        return out
    }

    /** Greedy CTC over [steps] x [classes]; class 0 is blank. */
    fun ctcDecode(probs: FloatArray, steps: Int, classes: Int, chars: List<String>): Pair<String, Float> {
        val text = StringBuilder()
        var scoreSum = 0f; var kept = 0; var previous = -1
        for (t in 0 until steps) {
            var best = 0; var bestP = probs[t * classes]
            for (c in 1 until classes) {
                val p = probs[t * classes + c]
                if (p > bestP) { best = c; bestP = p }
            }
            if (best != 0 && best != previous && best < chars.size) {
                text.append(chars[best]); scoreSum += bestP; kept++
            }
            previous = best
        }
        return text.toString() to (if (kept == 0) 0f else scoreSum / kept)
    }

    /** Dictionary file -> class labels: blank, the characters, a space. */
    fun labels(dictionary: String): List<String> =
        listOf("") + dictionary.split('\n').filter { it.isNotEmpty() } + listOf(" ")
}

class OcrEngine(assets: AssetManager) : AutoCloseable {
    private val env = OrtEnvironment.getEnvironment()
    private val det: OrtSession
    private val rec: OrtSession
    private val labels: List<String>

    init {
        OrtSession.SessionOptions().use { options ->
            options.setIntraOpNumThreads(2)
            det = env.createSession(assets.open("$ROOT/det.onnx").use { it.readBytes() }, options)
            rec = try {
                env.createSession(assets.open("$ROOT/rec_cyrillic.onnx").use { it.readBytes() }, options)
            } catch (error: Throwable) { det.close(); throw error }
        }
        labels = OcrMath.labels(assets.open("$ROOT/rec_cyrillic_dict.txt").bufferedReader().use { it.readText() })
    }

    data class Line(val text: String, val score: Float, val box: OcrBox)

    /** Lines top to bottom, boxes normalized to the image (0..1). */
    fun read(jpeg: ByteArray, minScore: Float = 0.5f): List<Line> {
        val image = BitmapFactory.decodeByteArray(jpeg, 0, jpeg.size)
            ?: throw IllegalArgumentException("Invalid JPEG")
        try {
            val (dw, dh) = OcrMath.detSize(image.width, image.height)
            val prob = run(det, detInput(image, dw, dh), longArrayOf(1, 3, dh.toLong(), dw.toLong()))
            val sx = dw.toFloat() / image.width; val sy = dh.toFloat() / image.height
            val lines = mutableListOf<Line>()
            for (box in OcrMath.boxes(prob, dw, dh)) {
                val x1 = (box.left / sx).toInt(); val y1 = (box.top / sy).toInt()
                val x2 = min(image.width, ceil(box.right / sx).toInt())
                val y2 = min(image.height, ceil(box.bottom / sy).toInt())
                if (x2 - x1 < 4 || y2 - y1 < 4) continue
                val crop = Bitmap.createBitmap(image, x1, y1, x2 - x1, y2 - y1)
                val rw = OcrMath.recWidth(crop.width, crop.height)
                val out = run(rec, recInput(crop, rw), longArrayOf(1, 3, OcrMath.REC_HEIGHT.toLong(), rw.toLong()))
                if (crop !== image) crop.recycle()
                val classes = labels.size
                val (text, score) = OcrMath.ctcDecode(out, out.size / classes, classes, labels)
                if (text.isNotBlank() && score >= minScore) {
                    lines.add(Line(text.trim(), score, OcrBox(x1.toFloat() / image.width,
                        y1.toFloat() / image.height, x2.toFloat() / image.width, y2.toFloat() / image.height)))
                }
            }
            return lines.sortedWith(compareBy({ it.box.top }, { it.box.left }))
        } finally {
            image.recycle()
        }
    }

    private fun run(session: OrtSession, input: FloatBuffer, shape: LongArray): FloatArray =
        OnnxTensor.createTensor(env, input, shape).use { tensor ->
            session.run(mapOf(session.inputNames.first() to tensor)).use { result ->
                val output = (result[0] as OnnxTensor).floatBuffer
                FloatArray(output.remaining()).also { output.get(it) }
            }
        }

    /** BGR, ImageNet mean/std applied in BGR order exactly as PaddleOCR does. */
    private fun detInput(image: Bitmap, w: Int, h: Int): FloatBuffer {
        val pixels = scaled(image, w, h)
        val data = FloatArray(3 * w * h)
        val plane = w * h
        for (i in pixels.indices) {
            val p = pixels[i]
            data[i] = ((p and 255) / 255f - 0.485f) / 0.229f
            data[plane + i] = (((p shr 8) and 255) / 255f - 0.456f) / 0.224f
            data[2 * plane + i] = (((p shr 16) and 255) / 255f - 0.406f) / 0.225f
        }
        return FloatBuffer.wrap(data)
    }

    /** BGR, (x / 255 - 0.5) / 0.5. */
    private fun recInput(image: Bitmap, w: Int): FloatBuffer {
        val h = OcrMath.REC_HEIGHT
        val pixels = scaled(image, w, h)
        val data = FloatArray(3 * w * h)
        for (i in pixels.indices) {
            val p = pixels[i]
            data[i] = (p and 255) / 127.5f - 1f
            data[w * h + i] = ((p shr 8) and 255) / 127.5f - 1f
            data[2 * w * h + i] = ((p shr 16) and 255) / 127.5f - 1f
        }
        return FloatBuffer.wrap(data)
    }

    private fun scaled(image: Bitmap, w: Int, h: Int): IntArray {
        val bitmap = if (image.width == w && image.height == h) image
        else Bitmap.createScaledBitmap(image, w, h, true)
        val pixels = IntArray(w * h)
        bitmap.getPixels(pixels, 0, w, 0, 0, w, h)
        if (bitmap !== image) bitmap.recycle()
        return pixels
    }

    override fun close() {
        det.close(); rec.close()
    }

    companion object { const val ROOT = "ocr" }
}

/** MethodChannel "navisense/ocr": read(jpeg) -> lines. Models load on first use. */
class OcrBridge(private val context: Context, messenger: BinaryMessenger) : AutoCloseable {
    private val channel = MethodChannel(messenger, "navisense/ocr")
    private val worker = Executors.newSingleThreadExecutor { Thread(it, "ocr") }
    private val main = Handler(Looper.getMainLooper())
    @Volatile private var engine: OcrEngine? = null
    @Volatile private var closed = false

    init {
        channel.setMethodCallHandler { call, result ->
            if (call.method != "read") { result.notImplemented(); return@setMethodCallHandler }
            val jpeg = call.argument<ByteArray>("jpeg")
            if (jpeg == null || jpeg.isEmpty()) { result.error("ocr", "JPEG required", null); return@setMethodCallHandler }
            worker.execute {
                try {
                    check(!closed) { "OCR closed" }
                    val started = SystemClock.elapsedRealtime()
                    val ocr = engine ?: OcrEngine(context.assets).also { engine = it }
                    val lines = ocr.read(jpeg).map {
                        mapOf("text" to it.text, "score" to it.score.toDouble(),
                            "left" to it.box.left.toDouble(), "top" to it.box.top.toDouble(),
                            "right" to it.box.right.toDouble(), "bottom" to it.box.bottom.toDouble())
                    }
                    val payload = mapOf("lines" to lines, "ms" to SystemClock.elapsedRealtime() - started)
                    main.post { result.success(payload) }
                } catch (error: Throwable) {
                    main.post { result.error("ocr", error.message, null) }
                }
            }
        }
    }

    override fun close() {
        closed = true
        channel.setMethodCallHandler(null)
        worker.execute { engine?.close(); engine = null }
        worker.shutdown()
    }
}
