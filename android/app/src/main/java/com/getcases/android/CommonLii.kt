package com.getcases.android

import android.annotation.SuppressLint
import android.content.Context
import android.net.Uri
import android.util.Base64
import android.view.View
import android.webkit.JavascriptInterface
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import org.json.JSONObject
import java.io.File
import java.io.OutputStream

/**
 * The English Reports' scans, from CommonLII, which lets people in and not
 * programs: its CloudFlare check is shown to the reader, who passes it as in
 * any browser, and never answered here.  The scan is then fetched by the case's
 * own page, in the web view that was let in; what lets it in is kept there, so
 * that the check is not met again until CloudFlare asks.
 */
class CommonLii(private val context: Context) {
    /** The web view, while it has something for the reader to answer. */
    var asking by mutableStateOf<WebView?>(null)
        private set

    private val one = Mutex()
    private var web: WebView? = null
    /** What the page now asked for came to: "", or why it cannot be had. */
    private var arrived = CompletableDeferred<String>()
    /** The scan as it comes. */
    private var out: OutputStream? = null
    private var written = CompletableDeferred<String>()
    private var listener: Listener? = null

    /** The reader closes the page they were asked about. */
    fun close() { arrived.complete(GAVE_UP) }

    /** The scan of *case*, as mobile_app.py names one: its path, or an error. */
    suspend fun scan(case: JSONObject, listener: Listener): JSONObject {
        val pdf = case.getString("pdf")
        Engine.keptScan(pdf).let { if (it.isNotEmpty()) return JSONObject().put("path", it) }
        val part = File(context.cacheDir, "engrep.part")
        val trouble = one.withLock {
            this.listener = listener
            try {
                listener.step("Opening the case on CommonLII…")
                open(case.getString("url")).ifEmpty {
                    listener.step("Getting the scan…")
                    fetch(pdf, part)
                }
            } finally {
                asking = null
                this.listener = null
            }
        }
        if (trouble.isNotEmpty()) return JSONObject().put("error", trouble)
        val path = Engine.keepScan(pdf, part.path)
        return if (path.isEmpty()) JSONObject().put("error", "CommonLII sent something that is not a scan.")
            else JSONObject().put("path", path)
    }

    /** Goes to the case's page: "" once there. */
    private suspend fun open(url: String): String {
        arrived = CompletableDeferred()
        view().loadUrl(url)
        val quick = withTimeoutOrNull(PAGE_MS) { arrived.await() }
        return when {
            quick != null -> quick
            asking == null -> SLOW
            // The reader has been asked, and may take their time.
            else -> withTimeoutOrNull(READER_MS) { arrived.await() } ?: SLOW
        }
    }

    /** Has the page fetch its own scan, and writes it to *to*. */
    private suspend fun fetch(url: String, to: File): String {
        written = CompletableDeferred()
        withContext(Dispatchers.IO) { out = to.outputStream().buffered() }
        view().evaluateJavascript(FETCH.replace("URL", JSONObject.quote(url)), null)
        val said = withTimeoutOrNull(SCAN_MS) { written.await() }
        withContext(Dispatchers.IO) { out?.close(); out = null }
        return when (said) {
            "" -> ""
            null -> SLOW
            "404" -> "CommonLII has no scan of this case."
            else -> "CommonLII did not send the scan ($said)."
        }
    }

    /** A page is there: is it the case's, or CloudFlare asking for a person? */
    private fun look(view: WebView, url: String) {
        if (Uri.parse(url).host?.endsWith("commonlii.org") != true) return
        view.evaluateJavascript(LOOK) {
            val status = it.toIntOrNull() ?: 0
            when {
                status < 0 -> if (asking == null && !arrived.isCompleted) {
                    listener?.step("CommonLII wants to know that a person is asking.")
                    asking = view
                }
                status == 404 -> arrived.complete("CommonLII has no page for this case.")
                status >= 400 -> arrived.complete("CommonLII did not let this phone in (HTTP $status).")
                else -> { asking = null; arrived.complete("") }
            }
        }
    }

    @SuppressLint("SetJavaScriptEnabled")
    private fun view(): WebView = web ?: WebView(context).apply {
        settings.javaScriptEnabled = true
        settings.domStorageEnabled = true
        // Not on screen until it asks, it has no size of its own.
        measure(
            View.MeasureSpec.makeMeasureSpec(1080, View.MeasureSpec.EXACTLY),
            View.MeasureSpec.makeMeasureSpec(1920, View.MeasureSpec.EXACTLY),
        )
        layout(0, 0, 1080, 1920)
        addJavascriptInterface(Bridge(), "GcScan")
        webViewClient = object : WebViewClient() {
            override fun onPageFinished(view: WebView, url: String) = look(view, url)
            override fun onReceivedError(view: WebView, request: WebResourceRequest, error: WebResourceError) {
                if (request.isForMainFrame) arrived.complete("CommonLII could not be reached. Check your internet connection.")
            }
            override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest) =
                request.url.scheme != "https"
        }
    }.also { web = it }

    /** Takes the scan from the page, a piece at a time, on the web view's
     *  thread.  All it can be given is what goes in that one file. */
    private inner class Bridge {
        private var got = 0
        @JavascriptInterface fun piece(data: String, total: Int, first: Boolean) {
            val bytes = Base64.decode(data, Base64.DEFAULT)
            got = if (first) bytes.size else got + bytes.size
            if (got > MOST_BYTES) { written.complete("it is too large"); return }
            try { out?.write(bytes) } catch (_: java.io.IOException) { written.complete("the phone is full"); return }
            listener?.received(got, total)
        }
        @JavascriptInterface fun done(why: String) { written.complete(why) }
    }

    private companion object {
        const val PAGE_MS = 40_000L
        const val READER_MS = 300_000L
        const val SCAN_MS = 180_000L
        const val MOST_BYTES = 200_000_000
        const val GAVE_UP = "CommonLII gives its scans to people only, and its check was closed."
        const val SLOW = "CommonLII took too long to answer. Try again in a moment."
        /** The status the page came with, or -1 for CloudFlare's check. */
        const val LOOK = """(() => {
            if (window._cf_chl_opt || document.querySelector("#challenge-form, #challenge-error-text")) return -1;
            const [came] = performance.getEntriesByType("navigation");
            return came && came.responseStatus || 0;
        })()"""
        const val FETCH = """(async () => {
            try {
                const got = await fetch(URL, { credentials: "same-origin" });
                if (!got.ok) { GcScan.done(String(got.status)); return; }
                const total = Number(got.headers.get("content-length")) || 0;
                const all = new Uint8Array(await got.arrayBuffer());
                for (let at = 0; at < all.length; at += 196608) {
                    let piece = "";
                    for (let i = at; i < Math.min(at + 196608, all.length); i += 8192) {
                        piece += String.fromCharCode(...all.subarray(i, Math.min(i + 8192, at + 196608)));
                    }
                    GcScan.piece(btoa(piece), total || all.length, at === 0);
                }
                GcScan.done("");
            } catch (error) { GcScan.done(String(error.message || error)); }
        })(); 0"""
    }
}
