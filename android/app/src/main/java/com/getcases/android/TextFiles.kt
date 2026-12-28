package com.getcases.android

import android.content.Context
import android.print.PdfFile
import android.print.PrintAttributes
import android.text.Html
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import java.io.File
import java.util.Locale

/** What a text can be written out as. */
enum class TextFormat(val label: String, val detail: String, val ending: String, val mime: String) {
    PDF("PDF", "Looks the same everywhere, and prints", "pdf", "application/pdf"),
    WORD("Word document", "Can be edited, in Word or Google Docs", "docx",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
}

/** A text to be written out: *html*, a reader's, under *title*. */
class TextToSend(val html: String, val title: String)

/** Writes *text* to *to*; says whether it could. */
suspend fun writeText(context: Context, text: TextToSend, format: TextFormat, to: File): Boolean = when (format) {
    TextFormat.PDF -> withTimeoutOrNull(PDF_MS) { writePdf(context, text, to) } ?: false
    TextFormat.WORD -> Engine.wordDocument(text.html, text.title, to)
}

private const val PDF_MS = 120_000L

/** The opinion as the phone would print it, by a web view never shown. */
private suspend fun writePdf(context: Context, text: TextToSend, to: File): Boolean = withContext(Dispatchers.Main) {
    val css = withContext(Dispatchers.IO) {
        listOf("reader.css", "print.css").joinToString("\n") { name ->
            context.assets.open("web/$name").bufferedReader().use { it.readText() }
        }
    }
    val web = WebView(context)
    try {
        val loaded = CompletableDeferred<Unit>()
        web.webViewClient = object : WebViewClient() {
            override fun onPageFinished(view: WebView, url: String) { loaded.complete(Unit) }
            override fun shouldInterceptRequest(view: WebView, request: WebResourceRequest): WebResourceResponse? =
                if (request.url.scheme == "data") null
                else WebResourceResponse("text/plain", null, 403, "Not fetched", null, null)
        }
        // Links only this app can follow are the words alone.
        val html = text.html.replace(Regex("""<a class="c" href="[^"]*">(.*?)</a>""",
            RegexOption.DOT_MATCHES_ALL), "$1")
        web.loadDataWithBaseURL(null, """<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>${Html.escapeHtml(text.title)}</title><style>$css</style></head>
<body><h1>${Html.escapeHtml(text.title)}</h1>$html</body></html>""", "text/html", "utf-8", null)
        loaded.await()
        val letter = Locale.getDefault().country in setOf("US", "CA", "MX", "PH", "")
        val written = CompletableDeferred<Boolean>()
        PdfFile.write(
            web.createPrintDocumentAdapter(text.title),
            PrintAttributes.Builder()
                .setMediaSize(if (letter) PrintAttributes.MediaSize.NA_LETTER else PrintAttributes.MediaSize.ISO_A4)
                .setResolution(PrintAttributes.Resolution("pdf", "pdf", 300, 300))
                .setMinMargins(PrintAttributes.Margins.NO_MARGINS)
                .build(),
            to,
        ) { written.complete(it) }
        written.await() && withContext(Dispatchers.IO) { to.length() > 0 }
    } catch (e: LinkageError) {
        // A phone whose Android keeps those callbacks to itself.
        android.util.Log.e("GetCases", "PDF", e)
        false
    } finally {
        web.destroy()
    }
}

/** Which kind of file, and whether it is sent or saved. */
@Composable
fun SendTextDialog(app: AppState) {
    val text = app.sending ?: return
    AlertDialog(
        { app.sending = null },
        title = { Text("Save or share the text") },
        text = {
            Column {
                Text(text.title, Modifier.padding(bottom = 12.dp), style = MaterialTheme.typography.bodyMedium)
                for (format in TextFormat.entries) {
                    Row(Modifier.fillMaxWidth().clickable { app.choices.textFormat = format }
                        .padding(vertical = 6.dp), verticalAlignment = Alignment.CenterVertically) {
                        RadioButton(app.choices.textFormat == format, { app.choices.textFormat = format })
                        Column(Modifier.padding(start = 8.dp)) {
                            Text(format.label, style = MaterialTheme.typography.bodyLarge)
                            Text(format.detail, style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant)
                        }
                    }
                }
            }
        },
        confirmButton = { TextButton({ app.send(text, save = false) }) { Text("Share") } },
        dismissButton = { TextButton({ app.send(text, save = true) }) { Text("Save") } },
    )
}
