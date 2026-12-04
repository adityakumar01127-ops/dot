package dev.dot.android

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Color
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import androidx.appcompat.app.AppCompatActivity
import androidx.core.app.ActivityCompat
import androidx.core.content.ContextCompat

/**
 * 3-Tap Android Setup & Activation Wizard for Dot.
 */
class MainActivity : AppCompatActivity() {

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(Color.parseColor("#111315"))
            setPadding(48, 80, 48, 48)
        }

        root.addView(TextView(this).apply {
            text = "Dot — Android Setup"
            textSize = 24f
            setTextColor(Color.WHITE)
        })

        root.addView(TextView(this).apply {
            text = "Activate your 12px floating OS agent in 3 taps:"
            textSize = 14f
            setTextColor(Color.parseColor("#9CA3AF"))
            setPadding(0, 12, 0, 36)
        })

        fun addStepButton(label: String, onClick: () -> Unit) {
            root.addView(Button(this).apply {
                text = label
                setTextColor(Color.WHITE)
                setBackgroundColor(Color.parseColor("#1D4ED8"))
                setPadding(24, 28, 24, 28)
                val lp = LinearLayout.LayoutParams(
                    LinearLayout.LayoutParams.MATCH_PARENT,
                    LinearLayout.LayoutParams.WRAP_CONTENT,
                )
                lp.bottomMargin = 24
                layoutParams = lp
                setOnClickListener { onClick() }
            })
        }

        addStepButton("1. Allow Floating Dot Overlay") {
            if (!Settings.canDrawOverlays(this)) {
                val i = Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION, Uri.parse("package:$packageName"))
                startActivity(i)
            } else {
                Toast.makeText(this, "Floating overlay already enabled ✓", Toast.LENGTH_SHORT).show()
            }
        }

        addStepButton("2. Enable Dot Accessibility Service") {
            startActivity(Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS))
        }

        addStepButton("3. Allow Microphone Permission") {
            if (ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
                ActivityCompat.requestPermissions(this, arrayOf(Manifest.permission.RECORD_AUDIO), 1001)
            } else {
                Toast.makeText(this, "Microphone already granted ✓", Toast.LENGTH_SHORT).show()
            }
        }

        addStepButton("Activate Floating Dot Now") {
            if (!Settings.canDrawOverlays(this)) {
                Toast.makeText(this, "Please complete Step 1 (Allow Floating Dot) first.", Toast.LENGTH_LONG).show()
                return@addStepButton
            }
            val svc = Intent(this, DotOverlayService::class.java)
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                startForegroundService(svc)
            } else {
                startService(svc)
            }
            Toast.makeText(this, "Dot is active on your screen edge!", Toast.LENGTH_SHORT).show()
        }

        setContentView(ScrollView(this).apply {
            setBackgroundColor(Color.parseColor("#111315"))
            addView(root)
        })
    }
}
