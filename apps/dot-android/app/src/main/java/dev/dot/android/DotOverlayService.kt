package dev.dot.android

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Intent
import android.graphics.Color
import android.graphics.PixelFormat
import android.graphics.drawable.GradientDrawable
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.IBinder
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import android.view.Gravity
import android.view.View
import android.view.WindowManager
import android.widget.Toast
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import okhttp3.OkHttpClient
import okhttp3.Request
import java.net.URLEncoder

/**
 * Edge-snapped 12dp carbon floating dot overlay (WindowManager TYPE_APPLICATION_OVERLAY).
 * Tap dot -> LISTENING (on-device Android SpeechRecognizer) -> executes fast local/YouTube/app actions.
 */
class DotOverlayService : Service() {

    private lateinit var wm: WindowManager
    private lateinit var dotView: View
    private lateinit var params: WindowManager.LayoutParams
    private var recognizer: SpeechRecognizer? = null
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
    private val http = OkHttpClient()

    override fun onCreate() {
        super.onCreate()
        startForegroundNotification()
        wm = getSystemService(WINDOW_SERVICE) as WindowManager

        val density = resources.displayMetrics.density
        val sizePx = (24 * density).toInt()

        dotView = View(this).apply {
            background = makeDotDrawable(active = false)
            contentDescription = "Dot floating assistant"
            setOnClickListener { startListening() }
        }

        val type = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY
        } else {
            @Suppress("DEPRECATION")
            WindowManager.LayoutParams.TYPE_PHONE
        }

        params = WindowManager.LayoutParams(
            sizePx,
            sizePx,
            type,
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE,
            PixelFormat.TRANSLUCENT,
        ).apply {
            gravity = Gravity.END or Gravity.CENTER_VERTICAL
            x = (8 * density).toInt()
        }

        wm.addView(dotView, params)
    }

    private fun makeDotDrawable(active: Boolean): GradientDrawable = GradientDrawable().apply {
        shape = GradientDrawable.OVAL
        setColor(Color.parseColor(if (active) "#1D4ED8" else "#111315"))
        setStroke(3, Color.parseColor(if (active) "#3B82F6" else "#4B5563"))
    }

    private fun startListening() {
        if (!SpeechRecognizer.isRecognitionAvailable(this)) {
            Toast.makeText(this, "On-device speech recognizer unavailable", Toast.LENGTH_SHORT).show()
            return
        }
        dotView.background = makeDotDrawable(active = true)
        recognizer?.destroy()
        recognizer = SpeechRecognizer.createSpeechRecognizer(this).apply {
            setRecognitionListener(object : RecognitionListener {
                override fun onResults(results: Bundle?) {
                    dotView.background = makeDotDrawable(active = false)
                    val heard = results?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull()
                    if (!heard.isNullOrBlank()) handleCommand(heard)
                }

                override fun onError(error: Int) {
                    dotView.background = makeDotDrawable(active = false)
                }

                override fun onReadyForSpeech(params: Bundle?) {}
                override fun onBeginningOfSpeech() {}
                override fun onRmsChanged(rmsdB: Float) {}
                override fun onBufferReceived(buffer: ByteArray?) {}
                override fun onEndOfSpeech() {}
                override fun onPartialResults(partialResults: Bundle?) {}
                override fun onEvent(eventType: Int, params: Bundle?) {}
            })
        }
        val intent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
            putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
            putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 1)
        }
        recognizer?.startListening(intent)
    }

    private fun handleCommand(raw: String) {
        val text = raw.trim()
        val low = text.lowercase()
        val svc = DotAccessibilityService.instance

        // Tier 2 guard: never auto-execute destructive / send / post commands
        if (DotSafetyGate.classify("unknown", text) == SafetyTier.T2_CONFIRM &&
            Regex("\\b(delete|send|post|pay|transfer|uninstall)\\b", RegexOption.IGNORE_CASE).containsMatchIn(low)
        ) {
            Toast.makeText(this, "Dot Tier 2 Guard: Confirmation required for \"$text\"", Toast.LENGTH_LONG).show()
            return
        }

        when {
            low.contains("scroll down") -> svc?.scrollForward()
            low.contains("scroll up") -> svc?.scrollBackward()
            low == "go back" || low == "back" -> svc?.goBack()
            low == "go home" || low == "home" -> svc?.goHome()
            low.startsWith("watch ") || low.startsWith("play ") || low.contains("want to watch ") -> {
                val query = low
                    .replace(Regex("^(?:i\\s+want\\s+to\\s+)?(?:watch|play)\\s+"), "")
                    .replace(Regex("\\b(recent|latest|new|video|videos)\\b"), "")
                    .trim()
                val recent = Regex("\\b(recent|latest|new|newest)\\b").containsMatchIn(low)
                if (query.isNotEmpty()) playYouTubeDirect(query, recent)
            }
            low.startsWith("open ") -> {
                val target = text.removePrefix("open ").removePrefix("Open ").trim()
                if (svc?.openAppByName(target) != true) {
                    Toast.makeText(this, "Could not find app \"$target\"", Toast.LENGTH_SHORT).show()
                }
            }
            else -> {
                if (svc?.clickByText(text) != true) {
                    Toast.makeText(this, "Dot heard: $text", Toast.LENGTH_SHORT).show()
                }
            }
        }
    }

    private fun playYouTubeDirect(query: String, sortRecent: Boolean) {
        scope.launch {
            val url = withContext(Dispatchers.IO) {
                val encoded = URLEncoder.encode(query, "UTF-8")
                val sp = if (sortRecent) "&sp=CAI%3D" else ""
                val searchUrl = "https://www.youtube.com/results?search_query=$encoded$sp"
                runCatching {
                    val req = Request.Builder()
                        .url(searchUrl)
                        .header("User-Agent", "Mozilla/5.0")
                        .build()
                    val html = http.newCall(req).execute().use { it.body?.string().orEmpty() }
                    val vid = Regex("\"videoRenderer\":\\{\"videoId\":\"([A-Za-z0-9_-]{11})\"")
                        .find(html)?.groupValues?.getOrNull(1)
                    if (vid != null) "https://www.youtube.com/watch?v=$vid" else searchUrl
                }.getOrDefault(searchUrl)
            }
            val intent = Intent(Intent.ACTION_VIEW, Uri.parse(url)).apply {
                addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            }
            startActivity(intent)
        }
    }

    private fun startForegroundNotification() {
        val channelId = "dot_overlay_channel"
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val nm = getSystemService(NotificationManager::class.java)
            nm.createNotificationChannel(
                NotificationChannel(channelId, "Dot Floating HUD", NotificationManager.IMPORTANCE_LOW),
            )
            val notif = Notification.Builder(this, channelId)
                .setContentTitle("Dot is active")
                .setContentText("Tap the edge dot to speak a command.")
                .setSmallIcon(android.R.drawable.ic_btn_speak_now)
                .build()
            startForeground(101, notif)
        }
    }

    override fun onDestroy() {
        scope.cancel()
        recognizer?.destroy()
        runCatching { wm.removeView(dotView) }
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null
}
