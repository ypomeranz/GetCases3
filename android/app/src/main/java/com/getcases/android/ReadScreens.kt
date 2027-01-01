@file:OptIn(ExperimentalMaterial3Api::class)

package com.getcases.android

import android.view.ViewGroup
import android.widget.FrameLayout
import androidx.compose.foundation.background
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.RowScope
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.automirrored.filled.KeyboardArrowLeft
import androidx.compose.material.icons.automirrored.filled.KeyboardArrowRight
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.KeyboardArrowDown
import androidx.compose.material.icons.filled.KeyboardArrowUp
import androidx.compose.material.icons.filled.MoreVert
import androidx.compose.material3.BottomAppBar
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LocalContentColor
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SegmentedButton
import androidx.compose.material3.SegmentedButtonDefaults
import androidx.compose.material3.SingleChoiceSegmentedButtonRow
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.hapticfeedback.HapticFeedbackType
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.platform.LocalHapticFeedback
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.onLongClick
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView

/** The bar over what is read: what it is, and the way back. */
@Composable
fun ReadBar(app: AppState, title: String, detail: String, actions: @Composable RowScope.() -> Unit = {}) {
    TopAppBar({
        Column {
            Text(title, style = CaseName, maxLines = if (detail.isEmpty()) 2 else 1, overflow = TextOverflow.Ellipsis)
            if (detail.isNotEmpty()) {
                Text(detail, style = MaterialTheme.typography.bodySmall, maxLines = 1, overflow = TextOverflow.Ellipsis,
                    color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
        }
    }, navigationIcon = { IconButton({ app.close() }) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "Back") } },
        actions = actions)
}

@Composable
private fun BookmarkButton(app: AppState, page: ReadPage) {
    val on = app.library.isBookmarked(page.key)
    IconButton({ app.toggleBookmark(page) }, enabled = page.key.isNotEmpty()) {
        Icon(icon(if (on) R.drawable.ic_bookmark else R.drawable.ic_bookmark_border),
            if (on) "Remove the bookmark" else "Bookmark",
            tint = if (on) MaterialTheme.colorScheme.primary else LocalContentColor.current)
    }
}

/** The ⋮ menu: *items* are what each says and does, those that can be done. */
@Composable
private fun MoreMenu(items: List<Pair<String, () -> Unit>>) {
    var open by remember { mutableStateOf(false) }
    Box {
        IconButton({ open = true }) { Icon(Icons.Filled.MoreVert, "More") }
        DropdownMenu(open, { open = false }) {
            for ((label, act) in items) DropdownMenuItem({ Text(label) }, { open = false; act() })
        }
    }
}

@Composable
private fun FindBar(page: ReadPage) {
    val words = page.finding ?: return
    val focus = LocalFocusManager.current
    val asked = remember { FocusRequester() }
    LaunchedEffect(Unit) { asked.requestFocus() }
    Row(Modifier.fillMaxWidth().padding(start = 20.dp, end = 4.dp), verticalAlignment = Alignment.CenterVertically) {
        Box(Modifier.weight(1f)) {
            if (words.isEmpty()) Text("Find", color = MaterialTheme.colorScheme.onSurfaceVariant)
            BasicTextField(words, page::find, Modifier.fillMaxWidth().focusRequester(asked), singleLine = true,
                textStyle = MaterialTheme.typography.bodyLarge.copy(color = MaterialTheme.colorScheme.onSurface),
                cursorBrush = SolidColor(MaterialTheme.colorScheme.primary),
                keyboardOptions = KeyboardOptions(imeAction = ImeAction.Search),
                keyboardActions = KeyboardActions(onSearch = { focus.clearFocus(); page.findNext(true) }))
        }
        if (words.isNotEmpty()) Text("${page.hits.first}/${page.hits.second}", Modifier.padding(horizontal = 8.dp),
            color = MaterialTheme.colorScheme.onSurfaceVariant)
        IconButton({ page.findNext(false) }) { Icon(Icons.Filled.KeyboardArrowUp, "The one before") }
        IconButton({ page.findNext(true) }) { Icon(Icons.Filled.KeyboardArrowDown, "The next") }
        IconButton(page::endFind) { Icon(Icons.Filled.Close, "Close") }
    }
}

/** The page's web view, which outlives this: it is kept as long as the page
 *  is, to be come back to as it was. */
@Composable
private fun Reader(page: ReadPage, modifier: Modifier = Modifier) {
    AndroidView(::FrameLayout, modifier.fillMaxSize(), onRelease = { it.removeAllViews() }) { holder ->
        val web = page.web(holder.context)
        if (web != null && web.parent !== holder) {
            (web.parent as? ViewGroup)?.removeView(web)
            holder.removeAllViews()
            holder.addView(web, FrameLayout.LayoutParams(-1, -1))
        }
    }
}

@Composable
fun CaseScreen(app: AppState, page: CasePage) {
    Scaffold(
        snackbarHost = { SnackbarHost(app.messages) },
        topBar = {
            ReadBar(app, page.title, page.detail) {
                BookmarkButton(app, page)
                val file = page.scanFile.takeIf { page.mode == "scan" }
                MoreMenu(buildList {
                    if (!page.loading && page.error.isEmpty()) add("Find in ${if (page.onScan) "PDF" else "text"}" to { page.find("") })
                    add("Copy citation" to page::copyCitation)
                    if (file != null) {
                        add("Share PDF" to { app.share(file, page.citation()) })
                        add("Save PDF" to { app.save(file, page.citation()) })
                    } else if (page.mode == "text" && !page.loading && page.error.isEmpty()) {
                        add("Save or share text" to { app.sending = page.toSend() })
                    }
                    add("Share citation" to { app.share(listOf(page.citation(), page.url).filter { it.isNotEmpty() }.joinToString("\n")) })
                    if (page.url.isNotEmpty()) add("Open in browser" to { app.browse(page.url) })
                    for ((name, url) in page.docket) add(name to { app.browse(url) })
                    if (!page.loading) add("Get it again" to page::again)
                })
            }
        },
    ) { padding ->
        Column(Modifier.padding(padding).fillMaxSize()) {
            if (page.finding != null) FindBar(page)
            else Row(Modifier.fillMaxWidth().padding(start = 16.dp, end = 8.dp, bottom = 4.dp),
                verticalAlignment = Alignment.CenterVertically) {
                SingleChoiceSegmentedButtonRow {
                    for ((i, mode) in listOf("text" to "Text", "scan" to "PDF").withIndex()) {
                        SegmentedButton(page.mode == mode.first, { page.show(mode.first) },
                            SegmentedButtonDefaults.itemShape(i, 2), icon = {}) { Text(mode.second) }
                    }
                }
                Box(Modifier.weight(1f).padding(start = 8.dp), Alignment.CenterEnd) {
                    if (page.mode == "scan") PageNumber(page.scanPage, Modifier.padding(end = 8.dp))
                    else if (page.parts.size > 1) PartsMenu(page)
                }
            }
            if (page.finding == null) SourceRow(app, page)
            HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
            when {
                page.error.isNotEmpty() -> Trouble(page.error, again = page::again,
                    other = if (page.mode == "scan") "Read its text" else "See the PDF") {
                    page.show(if (page.mode == "scan") "text" else "scan")
                }
                page.loading -> Loading(page.step, page.progress)
                else -> Reader(page)
            }
        }
    }
    val oyez = page.oyez
    if (page.showOyez && oyez != null) OyezSheet(app, oyez) { page.showOyez = false }
}

@Composable
private fun PageNumber(place: Pair<Int, Int>, modifier: Modifier = Modifier) {
    val (at, of) = place
    if (of > 0) Text("Page ${at + 1} of $of", modifier, style = MaterialTheme.typography.bodyMedium,
        color = MaterialTheme.colorScheme.onSurfaceVariant)
}

/** Where the text is from, the way to the cases citing it and, in a Supreme
 *  Court case, how the Justices voted. */
@Composable
private fun SourceRow(app: AppState, page: CasePage) {
    // Room for the buttons before they come, so that the text does not move then.
    Row(Modifier.fillMaxWidth().padding(start = 16.dp, end = 16.dp, bottom = 4.dp).heightIn(min = 48.dp),
        Arrangement.spacedBy(8.dp), Alignment.CenterVertically) {
        Source(app, page.source, page.url, Modifier.weight(1f))
        if (page.key.isNotEmpty()) CitingButton { app.openCiting(page) }
        page.oyez?.let { VoteButton(it) { page.showOyez = true } }
    }
}

/** Where what is read is from: held, it offers its address there. */
@Composable
private fun Source(app: AppState, name: String, url: String, modifier: Modifier = Modifier) {
    var open by remember { mutableStateOf(false) }
    val touch = LocalHapticFeedback.current
    Box(modifier) {
        Text(name, Modifier.fillMaxWidth().then(if (url.isEmpty()) Modifier else Modifier
            .pointerInput(url) {
                detectTapGestures(onLongPress = {
                    touch.performHapticFeedback(HapticFeedbackType.LongPress)
                    open = true
                })
            }
            .semantics { onLongClick("Copy the original link") { open = true; true } })
            .padding(vertical = 12.dp), maxLines = 1, overflow = TextOverflow.Ellipsis,
            style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        DropdownMenu(open, { open = false }) {
            DropdownMenuItem({ Text("Copy original link") }, { open = false; app.copy(url) })
            DropdownMenuItem({ Text("Open in browser") }, { open = false; app.browse(url) })
        }
    }
}

/** The writings of the opinion, to go to; it names the one being read. */
@Composable
private fun PartsMenu(page: CasePage) {
    var open by remember { mutableStateOf(false) }
    val reading = page.part ?: return
    Box {
        TextButton({ open = true }, Modifier.semantics {
            contentDescription = "Reading ${reading.writer}, ${reading.role}. ${page.parts.size} opinions"
        }, contentPadding = PaddingValues(horizontal = 8.dp)) {
            KindDot(reading.kind)
            Text(reading.name, Modifier.weight(1f, fill = false).padding(start = 8.dp), color = kindColor(reading.kind),
                style = MaterialTheme.typography.titleSmall, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Icon(Icons.Filled.KeyboardArrowDown, null, tint = kindColor(reading.kind))
        }
        DropdownMenu(open, { open = false }) {
            for (part in page.parts) DropdownMenuItem({
                Column(Modifier.padding(vertical = 6.dp)) {
                    Text(part.name, color = kindColor(part.kind),
                        fontWeight = if (part === reading) FontWeight.Bold else FontWeight.Medium)
                    if (part.writer.isNotEmpty()) Text(part.role, style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
            }, { open = false; page.go(part) },
                Modifier.background(if (part === reading) MaterialTheme.colorScheme.secondaryContainer else Color.Transparent),
                leadingIcon = { KindDot(part.kind) })
        }
    }
}

@Composable
private fun KindDot(kind: String) = Box(Modifier.size(10.dp).background(kindColor(kind), CircleShape))

/** The units a section is in, each a way to its table of contents. */
@Composable
private fun Crumbs(app: AppState, crumbs: List<Pair<String, String>>, here: String) {
    if (crumbs.isEmpty()) return
    Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = 8.dp),
        verticalAlignment = Alignment.CenterVertically) {
        crumbs.forEachIndexed { i, (address, label) ->
            if (i > 0) Text("›", color = MaterialTheme.colorScheme.onSurfaceVariant)
            TextButton({
                app.open(org.json.JSONObject().put("type", "unit").put("address", address).put("here", here)
                    .put("label", label))
            }) { Text(label, style = MaterialTheme.typography.labelLarge) }
        }
    }
    HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
}

@Composable
fun StatuteScreen(app: AppState, page: StatutePage) {
    Scaffold(
        snackbarHost = { SnackbarHost(app.messages) },
        topBar = {
            ReadBar(app, page.title, page.detail) {
                BookmarkButton(app, page)
                MoreMenu(buildList {
                    if (!page.loading && page.error.isEmpty()) add("Find in text" to { page.find("") })
                    add("Copy citation" to { app.copy(page.citation()) })
                    if (!page.loading && page.error.isEmpty()) add("Save or share text" to { app.sending = page.toSend() })
                    add("Share citation" to { app.share(listOf(page.citation(), page.url).filter { it.isNotEmpty() }.joinToString("\n")) })
                    if (page.url.isNotEmpty()) add("Open in browser" to { app.browse(page.url) })
                })
            }
        },
        bottomBar = {
            if (page.around.any { it.isNotEmpty() }) BottomAppBar(Modifier) {
                val (before, after) = page.around
                IconButton({ page.turnTo(before) }, enabled = before.isNotEmpty()) {
                    Icon(Icons.AutoMirrored.Filled.KeyboardArrowLeft, "The section before")
                }
                Text(page.note, Modifier.weight(1f), maxLines = 2, overflow = TextOverflow.Ellipsis,
                    style = MaterialTheme.typography.bodySmall, textAlign = androidx.compose.ui.text.style.TextAlign.Center)
                IconButton({ page.turnTo(after) }, enabled = after.isNotEmpty()) {
                    Icon(Icons.AutoMirrored.Filled.KeyboardArrowRight, "The next section")
                }
            }
        },
    ) { padding ->
        Column(Modifier.padding(padding).fillMaxSize()) {
            if (page.finding != null) FindBar(page) else Crumbs(app, page.crumbs, page.section)
            when {
                page.error.isNotEmpty() -> Trouble(page.error, again = page::again,
                    other = if (page.browse.isEmpty()) "" else "Open in browser") { app.browse(page.browse) }
                page.loading -> Loading("", null)
                else -> androidx.compose.runtime.key(page.spec) { Reader(page) }
            }
        }
    }
}

@Composable
fun UnitScreen(app: AppState, page: UnitPage) {
    Scaffold(
        snackbarHost = { SnackbarHost(app.messages) },
        topBar = {
            ReadBar(app, page.title, page.detail) {
                MoreMenu(buildList {
                    if (!page.loading && page.error.isEmpty()) add("Find in contents" to { page.find("") })
                    if (page.url.isNotEmpty()) add("Open in browser" to { app.browse(page.url) })
                })
            }
        },
    ) { padding ->
        Column(Modifier.padding(padding).fillMaxSize()) {
            if (page.finding != null) FindBar(page) else Crumbs(app, page.crumbs, "")
            when {
                page.error.isNotEmpty() -> Trouble(page.error, again = page::again)
                page.loading -> Loading("Reading the table of contents…", null)
                else -> Reader(page)
            }
        }
    }
}

@Composable
fun PdfScreen(app: AppState, page: PdfPage) {
    Scaffold(
        snackbarHost = { SnackbarHost(app.messages) },
        topBar = {
            ReadBar(app, page.title, page.detail) {
                BookmarkButton(app, page)
                val file = page.file
                MoreMenu(buildList {
                    val name = page.citation ?: page.title
                    if (file != null) add("Find in PDF" to { page.find("") })
                    if (page.citation != null) add("Copy citation" to page::copyCitation)
                    if (file != null) {
                        add("Share PDF" to { app.share(file, name) })
                        add("Save PDF" to { app.save(file, name) })
                    }
                    add("Open in browser" to { app.browse(page.url) })
                })
            }
        },
    ) { padding ->
        Column(Modifier.padding(padding).fillMaxSize()) {
            if (page.finding != null) FindBar(page)
            else Row(Modifier.fillMaxWidth().padding(horizontal = 16.dp), verticalAlignment = Alignment.CenterVertically) {
                Source(app, page.source, page.url, Modifier.weight(1f))
                PageNumber(page.at)
            }
            if (page.note.isNotEmpty()) {
                Text(page.note, Modifier.padding(start = 16.dp, end = 16.dp, bottom = 8.dp),
                    style = MaterialTheme.typography.bodySmall)
            }
            HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
            when {
                page.error.isNotEmpty() -> Trouble(page.error, again = page::again, other = "Open in browser") {
                    app.browse(page.url)
                }
                page.loading -> Loading(page.step, page.progress)
                else -> Reader(page)
            }
        }
    }
}
