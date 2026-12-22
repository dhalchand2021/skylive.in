package run.freefall.android

import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import okio.ByteString.Companion.toByteString
import org.json.JSONArray
import org.json.JSONObject
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.util.concurrent.Executors
import java.util.concurrent.ScheduledFuture
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger
import java.util.concurrent.atomic.AtomicLong

class FreefallWsClient(
    private val brainUrl: String,
    private val mode: String,
    private val allowDrive: Boolean,
    private val taskText: String,
    private val onLog: (String) -> Unit,
    private val onConfirm: (String, (Boolean) -> Unit) -> Unit
) {
    private val http = OkHttpClient.Builder().readTimeout(0, TimeUnit.MILLISECONDS).build()
    private val scheduler = Executors.newSingleThreadScheduledExecutor()
    private val startedNs = System.nanoTime()
    private val evtId = AtomicLong(0)
    private val seq = AtomicInteger(0)
    private val tableSerial = AtomicInteger(0)
    @Volatile private var sessionId: String? = null
    @Volatile private var ws: WebSocket? = null
    private var frameJob: ScheduledFuture<*>? = null
    @Volatile private var latestElements: JSONArray = JSONArray()

    private fun nowSec(): Double = (System.nanoTime() - startedNs) / 1_000_000_000.0

    fun start() {
        val req = Request.Builder().url(brainUrl).build()
        ws = http.newWebSocket(req, object : WebSocketListener() {
            override fun onOpen(webSocket: WebSocket, response: Response) {
                onLog("Connected to $brainUrl")
                sendSessionCreate(webSocket)
            }

            override fun onMessage(webSocket: WebSocket, text: String) {
                handleMessage(webSocket, text)
            }

            override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                onLog("WebSocket error: ${t.message}")
                stop()
            }

            override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
                onLog("Disconnected ($code)")
                stop()
            }
        })
    }

    fun stop() {
        frameJob?.cancel(true)
        ws?.close(1000, "stopped")
        ws = null
    }

    private fun sendEnvelope(socket: WebSocket, type: String, data: JSONObject) {
        val id = evtId.incrementAndGet()
        val env = JSONObject()
            .put("type", type)
            .put("id", "evt_%016x".format(id))
            .put("ts", nowSec())
            .put("data", data)
        sessionId?.let { env.put("session", it) }
        socket.send(env.toString())
    }

    private fun sendSessionCreate(socket: WebSocket) {
        val cap = ScreenCaptureService.instance
        val w = cap?.frameWidth ?: 720
        val h = cap?.frameHeight ?: 1280
        val modes = JSONArray().put("dry-run")
        if (mode != "dry-run") modes.put(mode)
        val display = JSONObject()
            .put("id", 1)
            .put("width_pt", w)
            .put("height_pt", h)
            .put("scale", 1.0)
            .put("origin", JSONArray().put(0.0).put(0.0))
        val data = JSONObject()
            .put("client", "freefall-android/0.2")
            .put("platform", "android")
            .put("displays", JSONArray().put(display))
            .put("modes", modes)
            .put("mode", mode)
            .put("input_backend", if (mode == "drive") "android-a11y" else "dry-run")
            .put("capabilities", JSONArray().put("ax.query").put("ax.elements"))
        if (mode == "drive") data.put("drive_consent", allowDrive)
        sendEnvelope(socket, "session.create", data)
    }

    private fun sendFrame(socket: WebSocket) {
        val cap = ScreenCaptureService.instance ?: return
        val captured = nowSec()
        val jpeg = cap.captureJpeg() ?: return
        val s = seq.incrementAndGet()
        val buf = ByteBuffer.allocate(13 + jpeg.size).order(ByteOrder.BIG_ENDIAN)
            .put(1.toByte())
            .putDouble(nowSec())
            .putInt(s)
            .put(jpeg)
        socket.send(buf.array().toByteString())
        sendEnvelope(
            socket,
            "media.frame.meta",
            JSONObject()
                .put("seq", s)
                .put("width", cap.frameWidth)
                .put("height", cap.frameHeight)
                .put("display", 1)
                .put("scale", cap.scale)
                .put("captured", captured)
        )
        val els = FreefallAccessibilityService.instance?.dumpElements(cap.scale) ?: JSONArray()
        latestElements = els
        val tId = "t${tableSerial.incrementAndGet()}"
        sendEnvelope(
            socket,
            "ax.elements",
            JSONObject()
                .put("table", tId)
                .put("frame_seq", s)
                .put("frame", JSONArray().put(cap.frameWidth).put(cap.frameHeight))
                .put("elements", els)
        )
    }

    private fun handleMessage(socket: WebSocket, text: String) {
        val env = JSONObject(text)
        val type = env.optString("type")
        val data = env.optJSONObject("data") ?: JSONObject()
        when (type) {
            "session.created" -> {
                sessionId = data.optString("session")
                onLog("Session $sessionId started")
                sendFrame(socket)
                if (taskText.isNotBlank()) {
                    sendEnvelope(socket, "input.text.append", JSONObject().put("text", taskText))
                }
                frameJob = scheduler.scheduleAtFixedRate({ sendFrame(socket) }, 1200, 1200, TimeUnit.MILLISECONDS)
            }
            "say" -> onLog("say: ${data.optString("text")}")
            "error" -> onLog("brain error: ${data.optString("message")}")
            "confirm.request" -> {
                val confirmId = data.optString("confirm_id")
                val summary = data.optString("summary")
                onConfirm(summary) { approved ->
                    sendEnvelope(
                        socket,
                        "confirm.reply",
                        JSONObject().put("confirm_id", confirmId).put("approved", approved)
                    )
                }
            }
            "ax.query" -> {
                val cap = ScreenCaptureService.instance
                sendEnvelope(
                    socket,
                    "ax.result",
                    JSONObject()
                        .put("query_id", data.optString("query_id"))
                        .put("app", JSONObject.NULL)
                        .put("elements", latestElements)
                        .put("frame", JSONArray().put(cap?.frameWidth ?: 720).put(cap?.frameHeight ?: 1280))
                )
            }
            "computer.commands" -> {
                val cmds = data.optJSONArray("cmds") ?: JSONArray()
                val results = JSONArray()
                for (i in 0 until cmds.length()) {
                    val cmd = cmds.getJSONObject(i)
                    val (ok, via, err) = executeCommand(cmd.optString("line"))
                    val res = JSONObject()
                        .put("cmd_id", cmd.optString("cmd_id"))
                        .put("ok", ok)
                        .put("at", nowSec())
                    if (via != null) res.put("observed", JSONObject().put("via", via))
                    if (err != null) res.put("error", err)
                    results.put(res)
                }
                sendEnvelope(socket, "computer.command.results", JSONObject().put("results", results))
                sendFrame(socket)
            }
            "task.updated" -> {
                val state = data.optString("state")
                if (state == "done" || state == "stopped") {
                    onLog("Task $state")
                    stop()
                }
            }
        }
    }

    private fun executeCommand(line: String): Triple<Boolean, String?, String?> {
        val parts = line.trim().split(Regex("\\s+"))
        if (parts.isEmpty()) return Triple(true, "noop", null)
        val verb = parts[0].lowercase()
        if (verb in setOf("say", "done", "note", "task", "inspect")) return Triple(true, "noop", null)
        if (verb == "wait" && parts.size >= 2) {
            Thread.sleep(parts[1].toLongOrNull()?.coerceAtMost(10_000L) ?: 0L)
            return Triple(true, "wait", null)
        }
        if (mode != "drive") return Triple(true, "dry-run", null)
        val a11y = FreefallAccessibilityService.instance ?: return Triple(false, null, "accessibility_not_enabled")
        val inv = 1.0 / (ScreenCaptureService.instance?.scale ?: 1.0)
        return when (verb) {
            "click" -> {
                val x = (parts[1].toDouble() * inv).toFloat()
                val y = (parts[2].toDouble() * inv).toFloat()
                Triple(a11y.tap(x, y), "android-tap", null)
            }
            "drag" -> {
                val x1 = (parts[1].toDouble() * inv).toFloat()
                val y1 = (parts[2].toDouble() * inv).toFloat()
                val x2 = (parts[3].toDouble() * inv).toFloat()
                val y2 = (parts[4].toDouble() * inv).toFloat()
                Triple(a11y.swipe(x1, y1, x2, y2), "android-swipe", null)
            }
            "scroll" -> {
                val x = (parts[1].toDouble() * inv).toFloat()
                val y = (parts[2].toDouble() * inv).toFloat()
                val dx = (parts[3].toDouble() * inv).toFloat()
                val dy = (parts[4].toDouble() * inv).toFloat()
                Triple(a11y.swipe(x, y, x - dx, y - dy, 250L), "android-scroll", null)
            }
            "type" -> {
                val text = line.substringAfter("\"", "").substringBeforeLast("\"", "")
                Triple(a11y.setTextOnFocused(text), "android-text", null)
            }
            "press" -> Triple(a11y.globalKey(parts[1]), "android-key", null)
            "open" -> {
                val pkg = line.substringAfter("\"", "").substringBeforeLast("\"", "")
                Triple(a11y.launchPackage(pkg), "android-launch", null)
            }
            else -> Triple(false, null, "unsupported_command: $verb")
        }
    }
}
