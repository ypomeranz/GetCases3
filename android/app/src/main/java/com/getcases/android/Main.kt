@file:OptIn(ExperimentalMaterial3Api::class)

package com.getcases.android

import android.view.ViewGroup
import android.webkit.WebView
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.consumeWindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.Search
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.key
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.vectorResource
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import org.json.JSONObject

@Composable
fun Main(app: AppState) {
    Surface(Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.background) {
        val page = app.pages.lastOrNull()
        if (page == null) Tabs(app)
        else key(page.id) {
            BackHandler { if (page is ReadPage && page.finding != null) page.endFind() else app.close() }
            when (page) {
                is CasePage -> CaseScreen(app, page)
                is StatutePage -> StatuteScreen(app, page)
                is UnitPage -> UnitScreen(app, page)
                is PdfPage -> PdfScreen(app, page)
                is CitingPage -> CitingScreen(app, page)
                is SettingsPage -> SettingsScreen(app)
                is LookUpPage -> Scaffold(topBar = { ReadBar(app, page.title, "") }) {
                    Loading("", null, Modifier.padding(it))
                }
                is ReadPage -> {}
            }
        }
        PersonAsked(app.scholar.asking, "Google Scholar", "Google wants to know that a person is asking. Answer it " +
            "to get the case from Google Scholar, or close this to go without.", app.scholar::close)
        PersonAsked(app.commonLii.asking, "CommonLII", "The English Reports are on CommonLII, which wants to know that " +
            "a person is asking. Answer it and the case opens here.", app.commonLii::close)
        SendTextDialog(app)
        ChooseDialog(app)
    }
}

@Composable
private fun Tabs(app: AppState) {
    BackHandler(app.tab != Tab.SEARCH) { app.tab = Tab.SEARCH }
    Scaffold(
        snackbarHost = { SnackbarHost(app.messages) },
        bottomBar = {
            NavigationBar {
                for (tab in Tab.entries) {
                    val on = app.tab == tab
                    NavigationBarItem(on, { app.tab = tab }, label = { Text(tab.label, maxLines = 1) }, icon = {
                        Icon(when (tab) {
                            Tab.SEARCH -> Icons.Filled.Search
                            Tab.COURT -> icon(R.drawable.ic_court)
                            Tab.BOOKMARKS -> icon(if (on) R.drawable.ic_bookmark else R.drawable.ic_bookmark_border)
                            Tab.HISTORY -> icon(R.drawable.ic_history)
                        }, null)
                    })
                }
            }
        },
    ) { padding ->
        val under = PaddingValues(bottom = padding.calculateBottomPadding())
        val inside = Modifier.padding(under).consumeWindowInsets(under)
        when (app.tab) {
            Tab.SEARCH -> SearchScreen(app, inside)
            Tab.COURT -> CourtScreen(app, inside)
            Tab.BOOKMARKS -> BookmarksScreen(app, inside)
            Tab.HISTORY -> HistoryScreen(app, inside)
        }
    }
}

/** Which of several cases a citation is to. */
@Composable
private fun ChooseDialog(app: AppState) {
    val asked = app.choosing ?: return
    AlertDialog({ app.choosing = null }, title = { Text(asked.getString("title")) }, text = {
        Column(Modifier.verticalScroll(rememberScrollState())) {
            for (choice in asked.getJSONArray("choices").objects()) {
                Text(choice.getString("label"), Modifier.fillMaxWidth().clickable {
                    app.choosing = null
                    app.open(choice.getJSONObject("target"))
                }.padding(vertical = 12.dp), style = CaseName)
            }
        }
    }, confirmButton = { TextButton({ app.choosing = null }) { Text("Cancel") } })
}

/** A site's page, when it wants to know that a person is asking. */
@Composable
private fun PersonAsked(web: WebView?, name: String, why: String, close: () -> Unit) {
    if (web == null) return
    Dialog(close, DialogProperties(usePlatformDefaultWidth = false)) {
        Surface(Modifier.fillMaxSize()) {
            Column(Modifier.safeDrawingPadding()) {
                Row(Modifier.padding(start = 16.dp, end = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f).padding(vertical = 8.dp)) {
                        Text(name, style = MaterialTheme.typography.titleMedium)
                        Text(why, style = MaterialTheme.typography.bodySmall)
                    }
                    IconButton(close) { Icon(Icons.Filled.Close, "Close") }
                }
                AndroidView({ web.apply { (parent as? ViewGroup)?.removeView(this) } }, Modifier.fillMaxSize())
            }
        }
    }
}

// ---------------------------------------------------------------------------
// Pieces the screens share
// ---------------------------------------------------------------------------

@Composable
fun icon(id: Int): ImageVector = ImageVector.vectorResource(id)

/** One case in a list: its name, then where it is reported. */
@Composable
fun CaseRow(
    title: String, detail: String, onClick: () -> Unit, modifier: Modifier = Modifier,
    end: String = "", snippet: String = "", snippetLines: Int = 2, trailing: @Composable () -> Unit = {},
) {
    Row(modifier.fillMaxWidth().clickable(onClick = onClick).padding(start = 20.dp, end = 8.dp),
        verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f).padding(top = 12.dp, bottom = 12.dp, end = 8.dp)) {
            Text(title, style = CaseName, maxLines = 3, overflow = TextOverflow.Ellipsis)
            val second = listOf(detail, end).filter { it.isNotEmpty() }.joinToString("  ·  ")
            if (second.isNotEmpty()) {
                Text(second, Modifier.padding(top = 2.dp), color = MaterialTheme.colorScheme.onSurfaceVariant,
                    style = MaterialTheme.typography.bodyMedium)
            }
            if (snippet.isNotEmpty()) {
                Text(snippet, Modifier.padding(top = 4.dp), maxLines = snippetLines, overflow = TextOverflow.Ellipsis,
                    style = MaterialTheme.typography.bodySmall)
            }
        }
        trailing()
    }
    HorizontalDivider(Modifier.padding(horizontal = 20.dp), color = MaterialTheme.colorScheme.outlineVariant)
}

/** A row of mobile_app.py's. */
@Composable
fun FoundRow(app: AppState, row: JSONObject, snippetLines: Int = 2, dated: Boolean = false) {
    CaseRow(
        row.getString("name"), row.optString("detail"),
        { app.open(JSONObject().put("type", "case").put("ref", row.getJSONObject("ref"))) },
        end = if (dated) "" else listOf(row.optString("court").takeIf { !row.optBoolean("scotus") }.orEmpty(),
            row.optString("year")).filter { it.isNotEmpty() }.joinToString(" "),
        snippet = row.optString("snippet"), snippetLines = snippetLines,
    )
}

@Composable
fun Loading(step: String, progress: Float?, modifier: Modifier = Modifier) {
    Column(modifier.fillMaxSize().padding(40.dp), Arrangement.Center, Alignment.CenterHorizontally) {
        if (progress == null) CircularProgressIndicator()
        else LinearProgressIndicator({ progress }, Modifier.fillMaxWidth(.7f))
        if (step.isNotEmpty()) {
            Spacer(Modifier.height(20.dp))
            Text(step, textAlign = TextAlign.Center, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
    }
}

/** What is said where there is nothing to show, and what can be done. */
@Composable
fun Trouble(
    text: String, modifier: Modifier = Modifier, again: (() -> Unit)? = null,
    other: String = "", onOther: () -> Unit = {},
) {
    Column(modifier.fillMaxSize().padding(36.dp), Arrangement.Center, Alignment.CenterHorizontally) {
        Text(text, textAlign = TextAlign.Center, style = MaterialTheme.typography.bodyLarge)
        Spacer(Modifier.height(20.dp))
        if (other.isNotEmpty()) Button(onOther) { Text(other) }
        if (again != null) OutlinedButton(again) { Text("Try again") }
    }
}

@Composable
fun Empty(title: String, text: String, modifier: Modifier = Modifier) {
    Box(modifier.fillMaxSize().padding(40.dp), Alignment.Center) {
        Column(horizontalAlignment = Alignment.CenterHorizontally) {
            Text(title, style = MaterialTheme.typography.titleMedium)
            Text(text, Modifier.padding(top = 8.dp), textAlign = TextAlign.Center,
                color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
    }
}
