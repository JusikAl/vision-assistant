package kz.navisense.app

import ai.onnxruntime.OnnxTensor
import ai.onnxruntime.OrtEnvironment
import ai.onnxruntime.OrtSession
import android.content.Context
import android.content.res.AssetManager
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.BitmapShader
import android.graphics.Canvas
import android.graphics.Matrix
import android.graphics.Paint
import android.graphics.Shader
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import io.flutter.plugin.common.BinaryMessenger
import io.flutter.plugin.common.MethodChannel
import java.nio.FloatBuffer
import java.util.ArrayDeque
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicInteger
import kotlin.math.atan2
import kotlin.math.ceil
import kotlin.math.cos
import kotlin.math.max
import kotlin.math.min
import kotlin.math.roundToInt
import kotlin.math.sin

/**
 * A text box in image pixels: [width] along the text, [angle] in degrees
 * clockwise on the picture (0: level text, 90: text running down).
 */
data class OcrBox(val cx: Double, val cy: Double, val width: Double, val height: Double, val angle: Double)

/**
 * PaddleOCR post-processing without OpenCV: DB connected components with the
 * smallest turned rectangle around each, and greedy CTC decoding. The same
 * steps in Python: tool/ocr/ocr_reference.py, measured by ocr_bench.py.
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

    /**
     * Quarter turns (clockwise on the picture) nearest to the phone's [roll].
     * The detector misses large upright-standing lines, so the picture is first
     * turned back by them: exact, and no empty corners that would look like text.
     */
    fun quarterTurns(roll: Double): Int = (roll / 90).roundToInt()

    /**
     * DBPostProcess: thresh 0.3, box_thresh 0.6, unclip_ratio 1.5. [prob] is
     * [width] x [height]; [scaleX] and [scaleY] are map pixels per image pixel.
     * [expected] is the angle at which level text appears on the picture (the
     * phone's roll). A rectangle has four possible text directions; the one
     * within 45 degrees of it is taken, so a phone on its side still reads.
     */
    fun boxes(
        prob: FloatArray,
        width: Int,
        height: Int,
        scaleX: Double = 1.0,
        scaleY: Double = 1.0,
        expected: Double = 0.0,
        thresh: Float = 0.3f,
        boxThresh: Float = 0.6f,
        unclip: Double = 1.5,
        minSize: Int = 3,
        maxBoxes: Int = 100,
    ): List<OcrBox> {
        require(prob.size >= width * height)
        val seen = BooleanArray(width * height)
        val queue = ArrayDeque<Int>()
        // Leftmost and rightmost pixel of the region in each row: enough for its hull.
        val from = IntArray(height); val to = IntArray(height)
        val out = mutableListOf<OcrBox>()
        for (start in 0 until width * height) {
            if (seen[start] || prob[start] <= thresh) continue
            seen[start] = true
            queue.add(start)
            val top = start / width
            var bottom = top
            from[top] = width; to[top] = -1
            var count = 0; var total = 0.0
            while (queue.isNotEmpty()) {
                val i = queue.poll()!!
                val x = i % width; val y = i / width
                count++; total += prob[i]
                // The scan meets the region in its top row, and the search
                // enters each next row from the one above it.
                if (y > bottom) { bottom = y; from[y] = width; to[y] = -1 }
                if (x < from[y]) from[y] = x
                if (x > to[y]) to[y] = x
                fun visit(n: Int) {
                    if (!seen[n] && prob[n] > thresh) { seen[n] = true; queue.add(n) }
                }
                if (y + 1 < height) visit(i + width)
                if (y > 0) visit(i - width)
                if (x + 1 < width) visit(i + 1)
                if (x > 0) visit(i - 1)
            }
            if (total / count < boxThresh) continue
            val corners = ArrayList<DoubleArray>((bottom - top + 1) * 4)
            for (y in top..bottom) for (x in intArrayOf(from[y], to[y] + 1)) for (edge in y..y + 1) {
                corners.add(doubleArrayOf(x / scaleX, edge / scaleY))
            }
            val box = smallestBox(hull(corners), expected)
            if (min(box.width, box.height) * min(scaleX, scaleY) < minSize) continue
            val d = box.width * box.height * unclip / (2 * (box.width + box.height))
            out.add(box.copy(width = box.width + 2 * d, height = box.height + 2 * d))
            if (out.size >= maxBoxes) break
        }
        return out
    }

    /** Andrew's monotone chain. */
    private fun hull(points: List<DoubleArray>): List<DoubleArray> {
        val sorted = points.sortedWith(compareBy({ it[0] }, { it[1] }))
        fun half(input: List<DoubleArray>): List<DoubleArray> {
            val chain = ArrayList<DoubleArray>()
            for (p in input) {
                while (chain.size > 1) {
                    val a = chain[chain.size - 2]; val b = chain[chain.size - 1]
                    if ((b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0]) > 0) break
                    chain.removeAt(chain.size - 1)
                }
                chain.add(p)
            }
            return chain.subList(0, chain.size - 1)
        }
        return half(sorted) + half(sorted.reversed())
    }

    /** One side of the smallest rectangle lies on an edge of the hull. */
    private fun smallestBox(hull: List<DoubleArray>, expected: Double): OcrBox {
        var best: OcrBox? = null
        for (i in hull.indices) {
            val a = hull[i]; val b = hull[(i + 1) % hull.size]
            val edge = Math.toDegrees(atan2(b[1] - a[1], b[0] - a[0]))
            // The same rectangle, described from the side nearest to level.
            val angle = expected + (edge - expected + 45).mod(90.0) - 45
            val c = cos(Math.toRadians(angle)); val s = sin(Math.toRadians(angle))
            var u1 = Double.MAX_VALUE; var u2 = -Double.MAX_VALUE
            var v1 = Double.MAX_VALUE; var v2 = -Double.MAX_VALUE
            for (p in hull) {
                val u = p[0] * c + p[1] * s; val v = p[1] * c - p[0] * s
                if (u < u1) u1 = u; if (u > u2) u2 = u
                if (v < v1) v1 = v; if (v > v2) v2 = v
            }
            val w = u2 - u1; val h = v2 - v1
            if (best == null || w * h < best.width * best.height - 1e-6) {
                val cu = (u1 + u2) / 2; val cv = (v1 + v2) / 2
                best = OcrBox(cu * c - cv * s, cu * s + cv * c, w, h, angle)
            }
        }
        return best!!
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

    /** Lets the first real picture skip the one-off setup of both models. */
    fun warmUp() {
        run(det, FloatBuffer.allocate(3 * 64 * 64), longArrayOf(1, 3, 64, 64))
        val h = OcrMath.REC_HEIGHT
        run(rec, FloatBuffer.allocate(3 * h * h), longArrayOf(1, 3, h.toLong(), h.toLong()))
    }

    /**
     * Text lines in no particular order. [roll] is how far the phone is turned
     * counter-clockwise (CompassMath.roll), which turns the picture clockwise by
     * as much; 0 when the sensor does not know. Boxes are in pixels of the
     * picture after [OcrMath.quarterTurns] are taken out.
     */
    fun read(jpeg: ByteArray, roll: Double = 0.0, minScore: Float = 0.5f): List<Line> {
        var image = BitmapFactory.decodeByteArray(jpeg, 0, jpeg.size)
            ?: throw IllegalArgumentException("Invalid JPEG")
        try {
            val turns = OcrMath.quarterTurns(roll)
            if (turns != 0) {
                val back = Matrix().apply { setRotate(-90f * turns) }
                val turned = Bitmap.createBitmap(image, 0, 0, image.width, image.height, back, false)
                image.recycle()
                image = turned
            }
            val (dw, dh) = OcrMath.detSize(image.width, image.height)
            val prob = run(det, detInput(image, dw, dh), longArrayOf(1, 3, dh.toLong(), dw.toLong()))
            val lines = mutableListOf<Line>()
            for (box in OcrMath.boxes(prob, dw, dh, dw.toDouble() / image.width,
                dh.toDouble() / image.height, roll - 90 * turns)) {
                if (min(box.width, box.height) < 4) continue
                val crop = crop(image, box)
                val rw = OcrMath.recWidth(crop.width, crop.height)
                val out = run(rec, recInput(crop, rw), longArrayOf(1, 3, OcrMath.REC_HEIGHT.toLong(), rw.toLong()))
                crop.recycle()
                val classes = labels.size
                val (text, score) = OcrMath.ctcDecode(out, out.size / classes, classes, labels)
                if (text.isNotBlank() && score >= minScore) lines.add(Line(text.trim(), score, box))
            }
            return lines
        } finally {
            image.recycle()
        }
    }

    /** The box turned level; past the picture's edge its border repeats. */
    private fun crop(image: Bitmap, box: OcrBox): Bitmap {
        val w = ceil(box.width).toInt(); val h = ceil(box.height).toInt()
        val shader = BitmapShader(image, Shader.TileMode.CLAMP, Shader.TileMode.CLAMP)
        shader.setLocalMatrix(Matrix().apply {
            setTranslate(-box.cx.toFloat(), -box.cy.toFloat())
            postRotate(-box.angle.toFloat())
            postTranslate(w / 2f, h / 2f)
        })
        val out = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888)
        val paint = Paint(Paint.FILTER_BITMAP_FLAG).apply { this.shader = shader }
        Canvas(out).drawRect(0f, 0f, w.toFloat(), h.toFloat(), paint)
        return out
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

/**
 * Held while the Vosk model or the wake phrase models load and while the text
 * reader loads or reads. Listening for the wake phrase does not take it.
 * Without it the app crashed inside libvosk.so (corrupted heap) in 5 of 8
 * starts on the x86_64 emulator, when both loaded at the same moment.
 */
object NativeModelLock

/**
 * MethodChannel "navisense/ocr": warmUp() loads the models ahead of the first
 * request, read(jpeg, roll) -> lines. One worker; a request replaced by a
 * newer one before its turn is dropped (error "superseded").
 */
class OcrBridge(private val context: Context, messenger: BinaryMessenger) : AutoCloseable {
    private val channel = MethodChannel(messenger, "navisense/ocr")
    private val worker = Executors.newSingleThreadExecutor { Thread(it, "ocr") }
    private val main = Handler(Looper.getMainLooper())
    private val latest = AtomicInteger()
    private var engine: OcrEngine? = null // worker thread only
    @Volatile private var closed = false

    init {
        channel.setMethodCallHandler { call, result ->
            when (call.method) {
                "warmUp" -> reply(result) {
                    val started = SystemClock.elapsedRealtime()
                    engine().warmUp()
                    mapOf("ms" to SystemClock.elapsedRealtime() - started)
                }
                "read" -> {
                    val jpeg = call.argument<ByteArray>("jpeg")
                    val roll = call.argument<Double>("roll") ?: 0.0
                    if (jpeg == null || jpeg.isEmpty() || !roll.isFinite()) {
                        result.error("ocr", "JPEG required", null)
                        return@setMethodCallHandler
                    }
                    val ticket = latest.incrementAndGet()
                    reply(result) {
                        check(ticket == latest.get()) { "superseded" }
                        val started = SystemClock.elapsedRealtime()
                        val lines = engine().read(jpeg, roll).map {
                            mapOf("text" to it.text, "score" to it.score.toDouble(),
                                "cx" to it.box.cx, "cy" to it.box.cy, "width" to it.box.width,
                                "height" to it.box.height, "angle" to it.box.angle)
                        }
                        mapOf("lines" to lines, "ms" to SystemClock.elapsedRealtime() - started)
                    }
                }
                else -> result.notImplemented()
            }
        }
    }

    private fun engine(): OcrEngine = engine ?: OcrEngine(context.assets).also { engine = it }

    private fun reply(result: MethodChannel.Result, work: () -> Map<String, Any>) = worker.execute {
        try {
            check(!closed) { "OCR closed" }
            val payload = synchronized(NativeModelLock) { work() }
            main.post { result.success(payload) }
        } catch (error: Throwable) {
            main.post { result.error("ocr", error.message, null) }
        }
    }

    override fun close() {
        closed = true
        channel.setMethodCallHandler(null)
        worker.execute { engine?.close(); engine = null }
        worker.shutdown()
    }
}
