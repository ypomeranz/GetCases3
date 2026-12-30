package com.getcases.android

import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.KeyboardArrowRight
import androidx.compose.material.icons.filled.KeyboardArrowDown
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.dp
import org.json.JSONObject

/** A citing case (mobile_citing.py's row). */
class CitingCase(said: JSONObject) {
    val name: String = said.getString("name")
    val where: String = said.optString("where")
    /** Google Scholar's bars, 0 to 3, for how much it discusses the case. */
    val depth = said.optInt("depth")
    val note: String = said.optString("note")
    /** What it says became of the case, "" for nothing. */
    val warning: String = said.optString("warning")
    /** Where it cites the case, and which of the words name it. */
    val passage = said.getJSONArray("passage").let { runs ->
        List(runs.length()) { i -> runs.getJSONArray(i).let { it.getString(0) to it.getBoolean(1) } }
    }
    /** What opens it, or null where there is nothing to open it by. */
    val target: JSONObject? = said.optJSONObject("target")
}

/** What the citing cases say became of the case (mobile_citing.py's said). */
class CitingWarnings(private val said: JSONObject) {
    val rows = said.getJSONArray("rows").objects().map(::CitingCase)
    val shown = said.getInt("shown")
    val grave = said.optBoolean("grave")
    val again = said.optBoolean("again")
    val causeTarget: JSONObject? = said.optJSONObject("cause_target")
    operator fun get(name: String): String = said.optString(name)
}

/** The cases citing the case *ref* names, and what they say became of it. */
class CitingPage(app: AppState, private val ref: JSONObject, val of: String) : Page(app) {
    override val title = "Citing cases"
    var rows by mutableStateOf(emptyList<CitingCase>())
        private set
    var warnings by mutableStateOf<CitingWarnings?>(null)
        private set
    /** Whether all the cases that warn of something are listed. */
    var everyWarning by mutableStateOf(false)
    /** Where the list is from and how many are on it; what there is to know of
     *  that; and why there are none. */
    var heading by mutableStateOf("")
        private set
    var note by mutableStateOf("")
        private set
    var none by mutableStateOf("")
        private set
    /** Why it goes no further, when it should. */
    var failure by mutableStateOf("")
        private set
    /** What can be done about it: what each says, and is called. */
    var actions by mutableStateOf(emptyList<Pair<String, String>>())
        private set
    var more by mutableStateOf(false)
        private set
    var loading by mutableStateOf(false)
        private set
    var newest by mutableStateOf(false)
        private set
    var courts by mutableStateOf(listOf("" to "Every court"))
        private set
    /** Those of the last so many years, or 0 for them all. */
    var years by mutableStateOf(0)
        private set
    var court by mutableStateOf("")
        private set
    /** Where in the list the reader is, to be come back to. */
    val place = LazyListState()
    /** The order asked for, or null for the list's own. */
    private var ordered: Boolean? = null
    private var index = 0
    private var asked = 0

    init { load(0) }

    fun order(newest: Boolean) { if (newest != this.newest) { ordered = newest; load(0) } }
    fun narrow(years: Int = this.years, court: String = this.court) {
        if (years == this.years && court == this.court) return
        this.years = years
        this.court = court
        load(0)
    }
    fun next() { if (!loading) load(index + 1) }
    /** One of the [actions]: the page that failed again, or another list. */
    fun act(first: String) = load(if (first.isEmpty() && failure.isNotEmpty() && rows.isNotEmpty()) index + 1 else 0, first)

    private fun load(wanted: Int, first: String = "") {
        val mine = ++asked
        loading = true
        failure = ""
        actions = emptyList()
        if (wanted == 0) { rows = emptyList(); none = ""; more = false; note = "" }
        app.launch {
            val got = Engine.citingCases(ref, JSONObject().put("index", wanted).put("first", first)
                .put("years", years).put("court", court).apply { ordered?.let { put("newest", it) } })
            if (mine != asked) return@launch       // the reader has asked for another since
            loading = false
            if (got.has("error") || got.optBoolean("failed")) {
                failure = got.optString("error").ifEmpty { got.optString("note") }
                actions = got.optJSONArray("actions")?.pairs() ?: listOf("Try again" to "")
            } else {
                index = wanted
                rows = rows + got.getJSONArray("rows").objects().map(::CitingCase)
                heading = got.optString("heading")
                note = got.optString("note")
                none = got.optString("none")
                more = got.optBoolean("more")
                newest = got.optBoolean("newest")
                actions = got.getJSONArray("actions").pairs()
                courts = got.getJSONArray("courts").pairs()
            }
            // After the list, which they would hold up.
            lookForWarnings()
        }
    }

    fun lookForWarnings(again: Boolean = false) {
        app.launch {
            Engine.citingWarnings(ref, again) { said -> app.launch { warnings = CitingWarnings(said) } }
        }
    }
}

/** The way from a case to those citing it. */
@Composable
fun CitingButton(onClick: () -> Unit) {
    Surface(onClick, shape = CircleShape, color = MaterialTheme.colorScheme.surfaceContainer) {
        Row(Modifier.heightIn(min = 34.dp).padding(start = 14.dp, end = 6.dp),
            Arrangement.spacedBy(4.dp), Alignment.CenterVertically) {
            Text("Citing cases", style = MaterialTheme.typography.labelLarge)
            Icon(Icons.AutoMirrored.Filled.KeyboardArrowRight, null, Modifier.size(18.dp),
                tint = MaterialTheme.colorScheme.onSurfaceVariant)
        }
    }
}

@Composable
fun CitingScreen(app: AppState, page: CitingPage) {
    Scaffold(
        snackbarHost = { SnackbarHost(app.messages) },
        topBar = { ReadBar(app, page.title, page.of) },
    ) { padding ->
        LazyColumn(Modifier.padding(padding).fillMaxSize(), page.place) {
            page.warnings?.let { said ->
                item { Warned(app, page, said) }
                items(if (page.everyWarning) said.rows else said.rows.take(said.shown)) { CitingRow(app, it) }
                if (!page.everyWarning && said.rows.size > said.shown) item {
                    TextButton({ page.everyWarning = true }, Modifier.padding(horizontal = 8.dp)) {
                        Text("Show all ${said.rows.size}")
                    }
                }
            }
            item { ListHead(page) }
            items(page.rows) { CitingRow(app, it) }
            item { ListFoot(page) }
        }
    }
}

/** What the citing cases say between them of the case. */
@Composable
private fun Warned(app: AppState, page: CitingPage, said: CitingWarnings) {
    val red = kindColor("dissent")
    Column(Modifier.fillMaxWidth().padding(start = 20.dp, end = 20.dp, top = 12.dp, bottom = 4.dp),
        Arrangement.spacedBy(6.dp)) {
        if (said["line"].isNotEmpty()) {
            Text((if (said.grave) "⚠ " else "") + said["line"] +
                if (said["cause"].isNotEmpty() && said["according"].isEmpty()) " by" else "",
                Modifier.semantics { heading() }, color = if (said.grave) red else MaterialTheme.colorScheme.onSurface,
                style = MaterialTheme.typography.titleMedium)
            if (said["cause"].isNotEmpty()) {
                val open = said.causeTarget
                val of = said["according"]
                Text((if (of.isEmpty()) "" else "by ") + said["cause"] + if (of.isEmpty()) "" else ", $of",
                    if (open == null) Modifier else Modifier.clickable { app.open(open) }.padding(vertical = 4.dp),
                    color = if (open == null) red else MaterialTheme.colorScheme.primary, style = CaseName)
            }
            if (said["exceptions"].isNotEmpty()) Text(said["exceptions"], style = MaterialTheme.typography.bodyMedium)
        }
        for (note in listOf("nobody", "asking", "trouble")) if (said[note].isNotEmpty()) Faint(said[note])
        if (said.again) OutlinedButton({ page.lookForWarnings(again = true) }) { Text("Look for warnings again") }
        if (said["caveat"].isNotEmpty()) Faint(said["caveat"])
    }
}

/** Where the list is from, and what orders and narrows it. */
@Composable
private fun ListHead(page: CitingPage) {
    Column(Modifier.fillMaxWidth().padding(top = 12.dp)) {
        Text(page.heading.ifEmpty { "The cases citing it" }, Modifier.padding(horizontal = 20.dp).semantics { heading() },
            style = MaterialTheme.typography.titleSmall)
        if (page.note.isNotEmpty()) Faint(page.note, Modifier.padding(horizontal = 20.dp, vertical = 4.dp))
        if (page.failure.isEmpty()) Actions(page)
        Row(Modifier.horizontalScroll(rememberScrollState()).padding(horizontal = 20.dp), Arrangement.spacedBy(8.dp)) {
            Choice(page.newest, listOf(false to "By relevance", true to "Newest first"), page.newest) { page.order(it) }
            Choice(page.years, listOf(0 to "Any year") + listOf(1, 5, 10, 25).map {
                it to if (it == 1) "The last year" else "The last $it years"
            }, page.years != 0) { page.narrow(years = it) }
            Choice(page.court, page.courts, page.court.isNotEmpty()) { page.narrow(court = it) }
        }
        HorizontalDivider(Modifier.padding(top = 8.dp), color = MaterialTheme.colorScheme.outlineVariant)
    }
}

/** One of the *choices*, on a chip that lists the others. */
@Composable
private fun <T> Choice(chosen: T, choices: List<Pair<T, String>>, on: Boolean, choose: (T) -> Unit) {
    var open by remember { mutableStateOf(false) }
    Box {
        FilterChip(on, { open = true }, { Text(choices.find { it.first == chosen }?.second.orEmpty()) },
            trailingIcon = { Icon(Icons.Filled.KeyboardArrowDown, null, Modifier.size(18.dp)) })
        DropdownMenu(open, { open = false }) {
            for ((value, label) in choices) DropdownMenuItem({
                Text(label, fontWeight = if (value == chosen) FontWeight.Bold else null)
            }, { open = false; choose(value) })
        }
    }
}

/** What comes after the cases read so far. */
@Composable
private fun ListFoot(page: CitingPage) {
    Column(Modifier.fillMaxWidth().padding(20.dp), Arrangement.spacedBy(8.dp), Alignment.CenterHorizontally) {
        when {
            page.loading -> {
                CircularProgressIndicator()
                if (page.rows.isEmpty()) Faint("Looking for the cases citing this one…")
            }
            page.failure.isNotEmpty() -> { Text(page.failure); Actions(page) }
            page.none.isNotEmpty() -> Faint(page.none)
            page.more -> OutlinedButton(page::next) { Text("More citing cases") }
        }
    }
}

@Composable
private fun Actions(page: CitingPage) {
    for ((label, first) in page.actions) TextButton({ page.act(first) }, Modifier.padding(horizontal = 8.dp)) { Text(label) }
}

@Composable
private fun CitingRow(app: AppState, case: CitingCase) {
    val open = case.target
    Column(Modifier.fillMaxWidth().then(if (open == null) Modifier else Modifier.clickable { app.open(open) })
        .padding(horizontal = 20.dp, vertical = 12.dp), Arrangement.spacedBy(3.dp)) {
        Text(case.name, style = CaseName)
        if (case.where.isNotEmpty()) Text(case.where, color = MaterialTheme.colorScheme.onSurfaceVariant,
            style = MaterialTheme.typography.bodyMedium)
        if (case.warning.isNotEmpty()) Text("⚠ ${case.warning}", color = kindColor("dissent"),
            style = MaterialTheme.typography.bodyMedium, fontWeight = FontWeight.Medium)
        if (case.depth > 0 || case.note.isNotEmpty()) Row(verticalAlignment = Alignment.CenterVertically) {
            // What the bars mean is in the note.
            if (case.depth > 0) Text("▮".repeat(case.depth) + "▯".repeat((3 - case.depth).coerceAtLeast(0)),
                Modifier.padding(end = 6.dp).clearAndSetSemantics {}, color = MaterialTheme.colorScheme.primary,
                style = MaterialTheme.typography.bodySmall)
            Faint(case.note)
        }
        if (case.passage.isNotEmpty()) Text(buildAnnotatedString {
            for ((words, names) in case.passage)
                if (names) withStyle(SpanStyle(fontWeight = FontWeight.Bold)) { append(words) } else append(words)
        }, Modifier.padding(top = 2.dp), style = MaterialTheme.typography.bodySmall)
    }
    HorizontalDivider(Modifier.padding(horizontal = 20.dp), color = MaterialTheme.colorScheme.outlineVariant)
}

@Composable
private fun Faint(text: String, modifier: Modifier = Modifier) = Text(text, modifier,
    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
