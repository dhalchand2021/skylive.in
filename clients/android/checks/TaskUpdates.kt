package run.freefall.android

import okhttp3.Request
import okhttp3.WebSocket
import okio.ByteString
import org.json.JSONArray
import org.json.JSONObject

// Standalone JVM check. Compile only this file and FreefallWsClient.kt with
// OkHttp 4.12.0, Okio JVM 3.6.0 and org.json 20250517. No Android SDK needed.
private class Socket : WebSocket {
    var closes = 0
    override fun close(code: Int, reason: String?): Boolean {
        closes++
        return true
    }

    override fun cancel() = error("Unexpected cancel")
    override fun send(text: String) = error("Unexpected text")
    override fun send(bytes: ByteString) = error("Unexpected frame")
    override fun request(): Request = error("Unexpected request")
    override fun queueSize() = 0L
}

private fun follow(lateForFirst: String?, terminal: String) {
    val socket = Socket()
    val title = "Check the list"
    val log = mutableListOf<String>()
    val client = FreefallWsClient("", "dry-run", false, title, log::add) { _, _ -> error("Unexpected confirmation") }

    // Invoke the real listener's handler without start(), a connection or a frame timer.
    val type = client.javaClass
    type.getDeclaredField("ws").apply { isAccessible = true }.set(client, socket)
    val receive = type.getDeclaredMethod("handleMessage", WebSocket::class.java, String::class.java)
    receive.isAccessible = true

    var sequence = 0
    fun update(id: Long, state: String, expectedCloses: Int = 0) {
        val task = JSONObject().put("task_id", id).put("state", state).put("title", title)
        sequence++
        val event = JSONObject().put("type", "task.updated").put("data", task)
            .put("id", "evt_$sequence").put("session", "s_test").put("ts", sequence)
        receive.invoke(client, socket, event.toString())
        check(socket.closes == expectedCloses) {
            "Task $id $state, expected $expectedCloses closes, saw ${socket.closes}"
        }
    }

    // Hub IDs can exceed the range of an Int.
    val first = 3_000_000_000_000_001L
    val second = first + 1
    update(first, "active")
    if (lateForFirst == null) {
        update(first, terminal, 1)
    } else {
        // Both tasks have the same title. Switch to the second before the first finishes.
        update(second, "queued")
        update(first, "queued")
        update(second, "active")
        log.clear()
        update(first, lateForFirst)
        check("Task $lateForFirst" !in log) { "Reported an unrelated terminal update" }
        update(second, terminal, 1)
    }
}

fun main() {
    val failures = mutableListOf<String>()
    for (lateForFirst in listOf(null, "done", "stopped")) {
        for (terminal in listOf("done", "stopped")) {
            try {
                follow(lateForFirst, terminal)
            } catch (error: IllegalStateException) {
                failures.add("lateForFirst=$lateForFirst, terminal=$terminal - ${error.message}")
            }
        }
    }
    check(failures.isEmpty()) { failures.joinToString("\n") }
}

// Only the types used by FreefallWsClient are needed outside Android.
internal interface ScreenCaptureService {
    companion object { val instance: ScreenCaptureService? = null }
    val frameWidth: Int
    val frameHeight: Int
    val scale: Double
    fun captureJpeg(): ByteArray?
}

internal interface FreefallAccessibilityService {
    companion object { val instance: FreefallAccessibilityService? = null }
    fun dumpElements(scale: Double): JSONArray
    fun tap(x: Float, y: Float): Boolean
    fun swipe(x1: Float, y1: Float, x2: Float, y2: Float, durationMs: Long = 300L): Boolean
    fun setTextOnFocused(text: String): Boolean
    fun globalKey(key: String): Boolean
    fun launchPackage(pkg: String): Boolean
}
