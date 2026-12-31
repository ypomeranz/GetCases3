package com.getcases.android

import android.annotation.SuppressLint
import android.content.Context
import android.graphics.Color
import android.net.Uri
import android.view.ActionMode
import android.view.Menu
import android.view.MenuItem
import android.view.View
import android.webkit.JavascriptInterface
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.webkit.WebViewAssetLoader
import org.json.JSONObject
import java.io.File
import java.io.FileInputStream

private const val HOST = "https://appassets.androidplatform.net"

/** What a reader tells the screen it is on, on the main thread. */
interface ReaderEvents {
    /** A link to a citation was touched. */
    fun follow(kind: String, value: String, words: String) {}
    /** The selection is to be copied with its citation. */
    fun cite(selection: JSONObject) {}
    /** The selection is to be looked up as a citation. */
    fun lookUp(words: String) {}
    fun textAt(place: String) {}
    /** The writing of the opinion being read is another. */
    fun partAt(id: String) {}
    fun scanAt(page: Int, pages: Int) {}
    fun found(which: Int, of: Int) {}
    fun failed(why: String) {}
}

/** A web view that shows only the app's own pages: an opinion, a statute or a
 *  scan (assets/web).  Text is selected and copied as anywhere on the phone,
 *  with "Copy with citation" beside "Copy". */
@SuppressLint("SetJavaScriptEnabled", "ViewConstructor")
class ReaderWeb(context: Context, private val events: ReaderEvents) : WebView(context) {
    private var scan: File? = null
    /** The object the page in it answers to: assets/web's `reader` or `scan`. */
    private var page = "reader"
    private var onReady: (() -> Unit)? = null

    private val loader = WebViewAssetLoader.Builder()
        .addPathHandler("/assets/", WebViewAssetLoader.AssetsPathHandler(context))
        .addPathHandler("/scan/") { _ ->
            scan?.let { WebResourceResponse("application/pdf", null, FileInputStream(it)) }
        }
        .build()

    init {
        settings.javaScriptEnabled = true
        settings.allowFileAccess = false
        settings.allowContentAccess = false
        settings.textZoom = 100
        setBackgroundColor(Color.TRANSPARENT)
        isVerticalScrollBarEnabled = true
        addJavascriptInterface(Bridge(), "Gc")
        webViewClient = object : WebViewClient() {
            override fun shouldInterceptRequest(view: WebView, request: WebResourceRequest) =
                loader.shouldInterceptRequest(request.url)
                    ?: if (request.url.scheme == "data" || request.url.scheme == "blob") null
                    // Nothing in a reader is fetched from anywhere else.
                    else WebResourceResponse("text/plain", null, 403, "Not fetched", null, null)

            override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
                val url = request.url
                if (url.scheme == "gc") {
                    events.follow(
                        url.getQueryParameter("k").orEmpty(), url.getQueryParameter("v").orEmpty(),
                        url.getQueryParameter("t").orEmpty(),
                    )
                }
                return true
            }

            override fun onPageFinished(view: WebView, url: String) {
                onReady?.invoke()
                onReady = null
            }
        }
    }

    /** *html*, a body made by page_html.py. */
    fun showText(html: String, dark: Boolean, size: Int, place: String, target: String) {
        page = "reader"
        settings.builtInZoomControls = false
        onReady = {
            when {
                target.isNotEmpty() -> call("go", target)
                place.startsWith(WORDS) -> call("goWords", place.removePrefix(WORDS))
                place.startsWith(PAGE) -> call("goPage", place.removePrefix(PAGE))
                place.isNotEmpty() -> call("restore", place)
            }
        }
        loadDataWithBaseURL(
            "$HOST/reader",
            """<!DOCTYPE html><html lang="en" class="${if (dark) "dark" else ""}"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src $HOST 'unsafe-inline'; script-src $HOST">
<meta name="viewport" content="width=device-width, initial-scale=1">
<link rel="stylesheet" href="/assets/web/reader.css"><script src="/assets/web/reader.js"></script></head>
<body style="font-size:${size}px">$html</body></html>""",
            "text/html", "utf-8", null,
        )
    }

    /** Puts in the links of a long opinion: *changed* is mobile_app.py's. */
    fun relink(changed: String) {
        val first = onReady
        val put = { evaluateJavascript("reader.relink($changed); 0", null) }
        // Not before the page they go in is there.
        if (first == null) put() else onReady = { first(); put() }
    }

    /** *mark*, if any, is looked for in the scan's words, to open at. */
    fun showScan(file: File, at: Int, dark: Boolean, mark: String = "") {
        page = "scan"
        scan = file
        settings.setSupportZoom(true)
        settings.builtInZoomControls = true
        settings.displayZoomControls = false
        loadUrl("$HOST/assets/web/pdf.html?file=/scan/${Uri.encode(file.name)}&page=$at&dark=${if (dark) 1 else 0}" +
            if (mark.isEmpty()) "" else "&mark=${Uri.encode(mark)}")
    }

    /** Calls *name* of the page's own functions. */
    fun call(name: String, vararg args: Any) {
        val said = args.joinToString { if (it is String) JSONObject.quote(it) else it.toString() }
        evaluateJavascript("if (typeof $page !== 'undefined') $page.$name($said); 0", null)
    }

    fun look(dark: Boolean, size: Int) = call("look", dark, size)

    private fun selected(then: (JSONObject) -> Unit) {
        evaluateJavascript("JSON.stringify($page.selection())") { said ->
            // A string of JSON, itself written as JSON.
            val text = org.json.JSONTokener(said).nextValue() as? String ?: return@evaluateJavascript
            if (text != "null") then(JSONObject(text))
        }
    }

    override fun startActionMode(callback: ActionMode.Callback, type: Int): ActionMode? =
        super.startActionMode(WithCitation(callback), type)

    /** The menu over a selection, with the app's own two in it. */
    private inner class WithCitation(private val own: ActionMode.Callback) : ActionMode.Callback2() {
        override fun onCreateActionMode(mode: ActionMode, menu: Menu): Boolean {
            val made = own.onCreateActionMode(mode, menu)
            menu.add(Menu.NONE, CITE, 1, "Copy with citation")
            menu.add(Menu.NONE, LOOK_UP, 90, "Look up")
            return made
        }
        override fun onPrepareActionMode(mode: ActionMode, menu: Menu) = own.onPrepareActionMode(mode, menu)
        override fun onActionItemClicked(mode: ActionMode, item: MenuItem): Boolean = when (item.itemId) {
            CITE -> { selected(events::cite); mode.finish(); true }
            LOOK_UP -> { selected { events.lookUp(it.getString("text")) }; mode.finish(); true }
            else -> own.onActionItemClicked(mode, item)
        }
        override fun onDestroyActionMode(mode: ActionMode) = own.onDestroyActionMode(mode)
        override fun onGetContentRect(mode: ActionMode, view: View, outRect: android.graphics.Rect) {
            if (own is ActionMode.Callback2) own.onGetContentRect(mode, view, outRect)
            else super.onGetContentRect(mode, view, outRect)
        }
    }

    /** `Gc` in the pages' scripts, called on a thread of the web view's. */
    private inner class Bridge {
        @JavascriptInterface fun at(place: String) { post { events.textAt(place) } }
        @JavascriptInterface fun part(id: String) { post { events.partAt(id) } }
        @JavascriptInterface fun page(index: Int, of: Int) { post { events.scanAt(index, of) } }
        @JavascriptInterface fun found(which: Int, of: Int) { post { events.found(which, of) } }
        @JavascriptInterface fun failed(why: String) { post { events.failed(why) } }
    }

    companion object {
        /** Before a page number, for a place that is one of the report's. */
        const val PAGE = "page:"
        /** Before where words of it are, as mobile_app.py's "at" says it. */
        const val WORDS = "words:"
        private const val CITE = 0x6701
        private const val LOOK_UP = 0x6702
    }
}
