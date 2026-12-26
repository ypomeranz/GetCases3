package com.getcases.android

import android.annotation.SuppressLint
import android.content.Context
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.view.View
import android.webkit.WebResourceRequest
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import org.json.JSONArray
import org.json.JSONObject
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

/**
 * Google Scholar's pages, loaded by an ordinary web view out of sight, for
 * mobile_scholar.py.  A page that asks whether the reader is a person is
 * never answered by the app: it is shown to the reader, and only where the
 * lookup is worth it ([fetch]'s `solve`).
 */
class ScholarWeb(private val context: Context) {
    /** The web view, while it has something for the reader to answer. */
    var asking by mutableStateOf<WebView?>(null)
        private set

    @Volatile private var closed = false
    private val main = Handler(Looper.getMainLooper())
    private var web: WebView? = null
    /** Whether the page asked for, or where it led, has begun to show. */
    @Volatile private var begun = false

    /** The reader closes the page they were asked about. */
    fun close() { closed = true; asking = null }

    /** Python's: waits for the page at *url*, and answers with what came of
     *  it as `{"state", "html"}`.  One page at a time. */
    @Synchronized
    fun fetch(url: String, solve: Boolean): String {
        closed = false
        onMain { begun = false; view().loadUrl(url) }
        var until = SystemClock.elapsedRealtime() + PAGE_MS
        var state = "wait"
        var html = ""
        try {
            while (SystemClock.elapsedRealtime() < until && !closed) {
                Thread.sleep(if (asking == null) 250 else 700)
                if (!begun) continue
                val (at, page) = shown() ?: continue
                html = page
                state = Engine.pageState(url, at, page)
                val consent = state == "blocked" && at.startsWith("https://consent.google.")
                when {
                    state == "wait" -> continue
                    (state == "challenge" || consent) && solve -> if (asking == null) {
                        until = SystemClock.elapsedRealtime() + READER_MS
                        onMain { asking = view() }
                    }
                    // Sent elsewhere once the reader had answered: on its way.
                    state == "blocked" && asking != null -> continue
                    else -> break
                }
            }
        } finally {
            onMain { asking = null }
        }
        return JSONObject().put("state", state).put("html", if (state == "page") html else "").toString()
    }

    /** The address and the source of the page now shown. */
    private fun shown(): Pair<String, String>? {
        var got: String? = null
        val done = CountDownLatch(1)
        main.post {
            view().evaluateJavascript("[location.href, document.documentElement.outerHTML]") {
                got = it
                done.countDown()
            }
        }
        done.await(5, TimeUnit.SECONDS)
        val pair = got?.takeIf { it != "null" }?.let(::JSONArray) ?: return null
        return pair.getString(0) to pair.getString(1)
    }

    private fun onMain(act: () -> Unit) {
        val done = CountDownLatch(1)
        main.post { try { act() } finally { done.countDown() } }
        done.await(10, TimeUnit.SECONDS)
    }

    @SuppressLint("SetJavaScriptEnabled")
    private fun view(): WebView = web ?: WebView(context).apply {
        settings.javaScriptEnabled = true
        settings.domStorageEnabled = true
        // Never on screen, it has no size of its own to lay a page out in.
        measure(
            View.MeasureSpec.makeMeasureSpec(1080, View.MeasureSpec.EXACTLY),
            View.MeasureSpec.makeMeasureSpec(1920, View.MeasureSpec.EXACTLY),
        )
        layout(0, 0, 1080, 1920)
        webViewClient = object : WebViewClient() {
            override fun onPageCommitVisible(view: WebView, url: String) { begun = true }
            override fun onPageFinished(view: WebView, url: String) { begun = true }
            override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest) =
                request.url.scheme != "https"
        }
    }.also { web = it }

    private companion object {
        const val PAGE_MS = 25_000L
        const val READER_MS = 300_000L
    }
}
