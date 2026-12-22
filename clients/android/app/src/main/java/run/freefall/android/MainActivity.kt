package run.freefall.android

import android.app.Activity
import android.content.Intent
import android.media.projection.MediaProjectionManager
import android.os.Bundle
import android.provider.Settings
import android.widget.Button
import android.widget.CheckBox
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity

class MainActivity : AppCompatActivity() {

    private var client: FreefallWsClient? = null
    private lateinit var logView: TextView

    private val captureLauncher =
        registerForActivityResult(ActivityResultContracts.StartActivityForResult()) { res ->
            if (res.resultCode == Activity.RESULT_OK && res.data != null) {
                val svc = Intent(this, ScreenCaptureService::class.java)
                    .putExtra(ScreenCaptureService.EXTRA_RESULT_CODE, res.resultCode)
                    .putExtra(ScreenCaptureService.EXTRA_DATA, res.data)
                startForegroundService(svc)
                appendLog("Screen capture started")
            } else {
                appendLog("Screen capture permission denied")
            }
        }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val brainInput = EditText(this).apply { setText("ws://127.0.0.1:8765/v1/session") }
        val taskInput = EditText(this).apply { hint = "What should Freefall do?" }
        val driveCheck = CheckBox(this).apply { text = "Allow Drive mode (touch & type)" }
        val a11yBtn = Button(this).apply {
            text = "1. Enable Accessibility Service"
            setOnClickListener { startActivity(Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS)) }
        }
        val capBtn = Button(this).apply {
            text = "2. Start Screen Capture"
            setOnClickListener {
                val mgr = getSystemService(MEDIA_PROJECTION_SERVICE) as MediaProjectionManager
                captureLauncher.launch(mgr.createScreenCaptureIntent())
            }
        }
        val runBtn = Button(this).apply {
            text = "3. Run Task"
            setOnClickListener {
                client?.stop()
                val mode = if (driveCheck.isChecked) "drive" else "dry-run"
                client = FreefallWsClient(
                    brainUrl = brainInput.text.toString().trim(),
                    mode = mode,
                    allowDrive = driveCheck.isChecked,
                    taskText = taskInput.text.toString().trim(),
                    onLog = { msg -> runOnUiThread { appendLog(msg) } },
                    onConfirm = { summary, reply ->
                        runOnUiThread {
                            AlertDialog.Builder(this@MainActivity)
                                .setTitle("Freefall Confirmation")
                                .setMessage(summary)
                                .setPositiveButton("Allow") { _, _ -> reply(true) }
                                .setNegativeButton("Deny") { _, _ -> reply(false) }
                                .setCancelable(false)
                                .show()
                        }
                    }
                ).also { it.start() }
            }
        }
        val stopBtn = Button(this).apply {
            text = "Stop"
            setOnClickListener { client?.stop() }
        }
        logView = TextView(this)

        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(32, 32, 32, 32)
            addView(brainInput)
            addView(taskInput)
            addView(driveCheck)
            addView(a11yBtn)
            addView(capBtn)
            addView(runBtn)
            addView(stopBtn)
            addView(logView)
        }
        setContentView(ScrollView(this).apply { addView(root) })
    }

    private fun appendLog(line: String) {
        logView.append("$line\n")
    }
}
