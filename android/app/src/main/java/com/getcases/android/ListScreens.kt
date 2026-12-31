@file:OptIn(ExperimentalMaterial3Api::class)

package com.getcases.android

import android.text.format.DateUtils
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowForward
import androidx.compose.material.icons.filled.ArrowDropDown
import androidx.compose.material.icons.filled.Clear
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.filled.Search
import androidx.compose.material.icons.outlined.Delete
import androidx.compose.material.icons.outlined.Settings
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.PrimaryTabRow
import androidx.compose.material3.Tab
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp

@Composable
private fun SectionLabel(text: String) {
    Text(text, Modifier.padding(start = 20.dp, end = 20.dp, top = 20.dp, bottom = 6.dp),
        style = MaterialTheme.typography.labelLarge, color = MaterialTheme.colorScheme.primary)
}

@Composable
private fun LineField(
    value: String, onChange: (String) -> Unit, hint: String, modifier: Modifier = Modifier, onGo: () -> Unit = {},
) {
    OutlinedTextField(
        value, onChange, modifier.fillMaxWidth(), placeholder = { Text(hint, maxLines = 1, overflow = TextOverflow.Ellipsis) },
        leadingIcon = { Icon(Icons.Filled.Search, null) },
        trailingIcon = {
            if (value.isNotEmpty()) IconButton({ onChange("") }) { Icon(Icons.Filled.Clear, "Clear") }
        },
        singleLine = true, shape = CircleShape,
        keyboardOptions = KeyboardOptions(KeyboardCapitalization.None, autoCorrectEnabled = false,
            imeAction = ImeAction.Search),
        keyboardActions = KeyboardActions(onSearch = { onGo() }),
        colors = OutlinedTextFieldDefaults.colors(
            focusedContainerColor = MaterialTheme.colorScheme.surfaceContainerLow,
            unfocusedContainerColor = MaterialTheme.colorScheme.surfaceContainer,
            unfocusedBorderColor = MaterialTheme.colorScheme.surfaceContainer,
        ),
    )
}

@Composable
fun SearchScreen(app: AppState, modifier: Modifier) {
    val search = app.search
    val focus = LocalFocusManager.current
    val go = { focus.clearFocus(); search.go() }
    Column(modifier.fillMaxSize().statusBarsPadding().imePadding()) {
        Row(Modifier.fillMaxWidth().padding(start = 20.dp, end = 4.dp, top = 4.dp),
            verticalAlignment = Alignment.CenterVertically) {
            Text("GetCases", Modifier.weight(1f), fontFamily = FontFamily.Serif, fontWeight = FontWeight.SemiBold,
                style = MaterialTheme.typography.headlineSmall)
            IconButton({ app.pages += SettingsPage(app) }) { Icon(Icons.Outlined.Settings, "Settings") }
        }
        LineField(search.query, search::type, "Case name, citation or statute",
            Modifier.padding(horizontal = 16.dp, vertical = 6.dp), go)
        Box(Modifier.height(4.dp)) { if (search.searching) LinearProgressIndicator(Modifier.fillMaxWidth()) }
        val results = search.results
        val list = rememberLazyListState()
        LaunchedEffect(search.query) { list.scrollToItem(0) }
        LazyColumn(Modifier.fillMaxSize(), list) {
            if (search.query.isBlank()) {
                val recent = app.library.history.take(12)
                if (recent.isEmpty()) item { Welcome(app) }
                else {
                    item { SectionLabel("Lately opened") }
                    items(recent, { it.key }) { KeptRow(app, it) }
                }
                return@LazyColumn
            }
            search.cited?.let { target -> item { OpenRow(target) { focus.clearFocus(); app.open(target) } } }
            if (results == null) {
                items(search.suggestions, { "s" + it.getString("key") }) { FoundRow(app, it) }
                if (!app.warm) item { Hint("Reading the list of cases…") }
                item { SearchRow(search.query, go) }
            } else {
                items(results.distinctBy { it.getString("key") }, { "r" + it.getString("key") }) { FoundRow(app, it) }
                if (results.isEmpty()) item {
                    Hint(if (search.searching) "Searching…" else "No cases were found for “${search.asked}”.")
                }
                if (search.note.isNotEmpty()) item { Hint(search.note) }
            }
        }
    }
}

@Composable
private fun Hint(text: String) {
    Text(text, Modifier.padding(20.dp), color = MaterialTheme.colorScheme.onSurfaceVariant)
}

/** What the line typed opens, when it is a citation. */
@Composable
private fun OpenRow(target: org.json.JSONObject, onClick: () -> Unit) {
    val ref = target.optJSONObject("ref")
    val label = when (target.optString("type")) {
        "case" -> listOf(ref?.optString("name").orEmpty(), ref?.optString("cite").orEmpty())
            .filter { it.isNotEmpty() }.joinToString(", ") +
            ref?.optString("pin").orEmpty().let { if (it.isEmpty()) "" else ", at $it" }
        "statute", "unit" -> target.getString("label")
        "pdf" -> target.getString("title")
        "browse" -> target.getString("url").host()
        "lookup" -> target.optString("label").ifEmpty { "this case" }
        "engrep" -> target.getJSONObject("case").getString("before")
        "choose" -> "one of ${target.getJSONArray("choices").length()} cases cited so"
        else -> return
    }
    Row(Modifier.fillMaxWidth().clickable(onClick = onClick).padding(horizontal = 20.dp, vertical = 14.dp),
        Arrangement.spacedBy(16.dp), Alignment.CenterVertically) {
        Icon(Icons.AutoMirrored.Filled.ArrowForward, null, tint = MaterialTheme.colorScheme.primary)
        Text("Open $label", color = MaterialTheme.colorScheme.primary, fontWeight = FontWeight.Medium)
    }
    HorizontalDivider(Modifier.padding(horizontal = 20.dp), color = MaterialTheme.colorScheme.outlineVariant)
}

@Composable
private fun SearchRow(query: String, onClick: () -> Unit) {
    Row(Modifier.fillMaxWidth().clickable(onClick = onClick).padding(horizontal = 20.dp, vertical = 16.dp),
        Arrangement.spacedBy(16.dp), Alignment.CenterVertically) {
        Icon(Icons.Filled.Search, null, tint = MaterialTheme.colorScheme.primary)
        Text("Search for “$query”", color = MaterialTheme.colorScheme.primary)
    }
}

@Composable
private fun Welcome(app: AppState) {
    Column(Modifier.padding(20.dp), Arrangement.spacedBy(4.dp)) {
        Text("Type a case’s name, or a citation:", color = MaterialTheme.colorScheme.onSurfaceVariant)
        for (line in listOf("Marbury v. Madison", "410 U.S. 113", "42 U.S.C. § 1983", "29 C.F.R. § 1614.105",
            "Fed. R. Evid. 404(b)", "U.S. Const. amend. XIV")) {
            TextButton({ app.search.type(line) }) { Text(line, fontFamily = FontFamily.Serif) }
        }
    }
}

@Composable
private fun KeptRow(app: AppState, entry: Kept, trailing: @Composable () -> Unit = {}) {
    CaseRow(entry.title, entry.detail, { app.open(entry) }, trailing = trailing)
}

// ---------------------------------------------------------------------------

@Composable
fun CourtScreen(app: AppState, modifier: Modifier) {
    val court = app.court
    LaunchedEffect(Unit) { court.shown() }
    var choosing by remember { mutableStateOf(false) }
    var orders by rememberSaveable { mutableStateOf(false) }
    Column(modifier.fillMaxSize()) {
        TopAppBar({
            Box {
                Row(Modifier.clickable { choosing = true }, verticalAlignment = Alignment.CenterVertically) {
                    Text(if (court.term == 0) "Latest opinions" else "October Term ${2000 + court.term}")
                    Icon(Icons.Filled.ArrowDropDown, "Choose a term")
                }
                DropdownMenu(choosing, { choosing = false }) {
                    DropdownMenuItem({ Text("Latest opinions") }, { choosing = false; court.choose(0) })
                    // The Court's site has each term's slip opinions from 2017 on.
                    for (term in court.thisTerm downTo 17) {
                        DropdownMenuItem({ Text("October Term ${2000 + term}") }, { choosing = false; court.choose(term) })
                    }
                }
            }
        }, actions = { IconButton(court::load) { Icon(Icons.Filled.Refresh, "Refresh") } })
        if (court.term == 0) {
            PrimaryTabRow(if (orders) 1 else 0) {
                Tab(!orders, { orders = false }, text = { Text("Opinions of the Court") })
                Tab(orders, { orders = true }, text = { Text("Relating to orders") })
            }
        }
        val rows = if (orders && court.term == 0) court.orders else court.opinions
        PullToRefreshBox(court.loading, court::load, Modifier.fillMaxSize()) {
            when {
                rows.isNotEmpty() -> LazyColumn(Modifier.fillMaxSize()) {
                    if (court.error.isNotEmpty()) item { Hint("${court.error} These are the opinions last read.") }
                    items(rows, { it.getString("key") }) { FoundRow(app, it, snippetLines = 5, dated = true) }
                }
                court.error.isNotEmpty() -> Trouble(court.error, again = court::load)
                !court.loading -> Empty("No opinions yet", "The Court has issued none this term.")
                else -> Box(Modifier.fillMaxSize())
            }
        }
    }
}

// ---------------------------------------------------------------------------

@Composable
fun BookmarksScreen(app: AppState, modifier: Modifier) {
    var wanted by rememberSaveable { mutableStateOf("") }
    Column(modifier.fillMaxSize()) {
        TopAppBar({ Text("Bookmarks") })
        val all = app.library.bookmarks
        if (all.isEmpty()) {
            Empty("No bookmarks yet", "Touch the bookmark at the top of a case or a statute to keep it here.")
            return@Column
        }
        if (all.size > 8 || wanted.isNotEmpty()) {
            LineField(wanted, { wanted = it }, "Find a bookmark", Modifier.padding(horizontal = 16.dp, vertical = 4.dp))
        }
        LazyColumn(Modifier.fillMaxSize()) {
            items(all.matching(wanted), { it.key }) { entry ->
                KeptRow(app, entry) {
                    IconButton({ app.removeBookmark(entry) }) {
                        Icon(icon(R.drawable.ic_bookmark), "Remove the bookmark", tint = MaterialTheme.colorScheme.primary)
                    }
                }
            }
        }
    }
}

/** Those with every word of *wanted* in their name or citation. */
private fun List<Kept>.matching(wanted: String): List<Kept> {
    val words = wanted.lowercase().split(' ').filter { it.isNotEmpty() }
    return filter { entry -> words.all { it in "${entry.title} ${entry.detail}".lowercase() } }
}

@Composable
fun HistoryScreen(app: AppState, modifier: Modifier) {
    var wanted by rememberSaveable { mutableStateOf("") }
    var clearing by remember { mutableStateOf(false) }
    val all = app.library.history
    Column(modifier.fillMaxSize()) {
        TopAppBar({ Text("History") }, actions = {
            if (all.isNotEmpty()) IconButton({ clearing = true }) { Icon(Icons.Outlined.Delete, "Clear the history") }
        })
        if (all.isEmpty()) {
            Empty("Nothing opened yet", "The cases and statutes you open are listed here.")
            return@Column
        }
        if (all.size > 8 || wanted.isNotEmpty()) {
            LineField(wanted, { wanted = it }, "Find in the history", Modifier.padding(horizontal = 16.dp, vertical = 4.dp))
        }
        LazyColumn(Modifier.fillMaxSize()) {
            for ((day, entries) in all.matching(wanted).groupBy { dayOf(it.at) }) {
                item(day) { SectionLabel(day) }
                items(entries, { it.key }) { entry ->
                    KeptRow(app, entry) {
                        IconButton({ app.library.forget(entry.key) }) {
                            Icon(Icons.Filled.Clear, "Remove from the history",
                                tint = MaterialTheme.colorScheme.onSurfaceVariant)
                        }
                    }
                }
            }
        }
    }
    if (clearing) AlertDialog(
        { clearing = false }, title = { Text("Clear the history?") },
        text = { Text("Your bookmarks are kept.") },
        confirmButton = { TextButton({ clearing = false; app.library.clearHistory() }) { Text("Clear") } },
        dismissButton = { TextButton({ clearing = false }) { Text("Cancel") } },
    )
}

private fun dayOf(at: Long): String = when {
    DateUtils.isToday(at) -> "Today"
    DateUtils.isToday(at + DateUtils.DAY_IN_MILLIS) -> "Yesterday"
    else -> java.text.DateFormat.getDateInstance(java.text.DateFormat.LONG).format(java.util.Date(at))
}
