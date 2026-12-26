package com.getcases.android

import android.content.Intent
import android.graphics.Color
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.activity.viewModels
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.runtime.LaunchedEffect

class MainActivity : ComponentActivity() {
    private val app: AppState by viewModels()
    private val where = registerForActivityResult(ActivityResultContracts.StartActivityForResult()) {
        app.saveAt(it.data?.data)
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        app.context = this
        app.askWhere = where::launch
        setContent {
            val dark = when (app.choices.theme) {
                "light" -> false
                "dark" -> true
                else -> isSystemInDarkTheme()
            }
            LaunchedEffect(dark) {
                app.dark = dark
                val bars = if (dark) SystemBarStyle.dark(Color.TRANSPARENT)
                    else SystemBarStyle.light(Color.TRANSPARENT, 0x66000000)
                enableEdgeToEdge(bars, bars)
            }
            GetCasesTheme(dark) { Main(app) }
        }
        if (savedInstanceState == null) shared(intent)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        shared(intent)
    }

    /** Words another app has shared: a citation, or a case to look for. */
    private fun shared(intent: Intent?) {
        if (intent?.action != Intent.ACTION_SEND) return
        intent.getStringExtra(Intent.EXTRA_TEXT)?.takeIf { it.isNotBlank() }?.let { app.lookUp(it.take(500)) }
    }

    override fun onStop() {
        super.onStop()
        app.library.saveMoves()
    }

    override fun onDestroy() {
        app.leave()
        super.onDestroy()
    }
}
