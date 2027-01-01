package com.getcases.android

import android.app.Application
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.net.ConnectivityManager
import android.net.Network
import android.net.Uri
import android.os.Build
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.SnackbarResult
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.core.content.FileProvider
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.io.File

enum class Tab(val label: String) { SEARCH("Search"), COURT("Supreme Court"), BOOKMARKS("Bookmarks"), HISTORY("History") }

/** Everything the screens show, and what touching them does. */
class AppState(application: Application) : AndroidViewModel(application) {
    val library = Library(application)
    val choices = Choices(application)
    val scholar = ScholarWeb(application)
    val commonLii = CommonLii(application)
    val messages = SnackbarHostState()
    val search = SearchState(this)
    val court = CourtState(this)

    var tab by mutableStateOf(Tab.SEARCH)
    val pages = mutableStateListOf<Page>()
    /** The activity the web views are made in, while there is one. */
    var context: Context? = null
    var dark = false
        set(value) {
            if (field == value) return
            field = value
            look()
        }
    /** Whether the names of the cases have been read. */
    var warm by mutableStateOf(false)
        private set
    var hasToken by mutableStateOf(true)
    /** Whether states' cases are cited by the numbers their courts gave them. */
    var stateNumbers by mutableStateOf(false)
    /** The text the reader is choosing a kind of file for. */
    var sending by mutableStateOf<TextToSend?>(null)
    /** A citation that several cases answer to, while one is chosen. */
    var choosing by mutableStateOf<JSONObject?>(null)
    /** Asks where a file is to be saved: MainActivity's. */
    var askWhere: ((Intent) -> Unit)? = null
    private var saving: File? = null

    private val networks = object : ConnectivityManager.NetworkCallback() {
        private var last: Network? = null
        override fun onAvailable(network: Network) {
            if (last != null && last != network) launch { Engine.networkChanged() }
            last = network
        }
    }

    init {
        launch {
            val recent = JSONArray(library.history.filter { it.target.optString("type") == "case" }.take(60)
                .map { it.target.getJSONObject("ref") })
            Engine.start(scholar, recent.toString())
            warm = true
        }
        launch { hasToken = Engine.hasToken(); stateNumbers = Engine.citesByStateNumbers() }
        application.getSystemService(ConnectivityManager::class.java)
            .registerDefaultNetworkCallback(networks)
    }

    override fun onCleared() {
        getApplication<Application>().getSystemService(ConnectivityManager::class.java)
            .unregisterNetworkCallback(networks)
    }

    fun launch(act: suspend CoroutineScope.() -> Unit): Job = viewModelScope.launch(block = act)

    // -- Opening things ----------------------------------------------------

    /** Shows what a *target* of mobile_app.py's names. */
    fun open(target: JSONObject, mode: String = "") {
        when (target.optString("type")) {
            "case" -> push(CasePage(this, JSONObject(target.getJSONObject("ref").toString()), mode))
            "statute" -> push(StatutePage(this, target.getString("kind"), target.getString("spec"),
                target.optString("label")))
            "unit" -> push(UnitPage(this, target.getString("address"), target.optString("here"),
                target.optString("label")))
            "pdf" -> push(PdfPage(this, target.getString("url"), target.getString("title"),
                note = target.optString("note")))
            "engrep" -> target.getJSONObject("case").let { push(PdfPage(this, it.getString("url"), it.getString("name"), it)) }
            "choose" -> choosing = target
            "lookup" -> push(LookUpPage(this, target.getString("kind"), target.getString("value")))
            "browse" -> browse(target.getString("url"))
            else -> say(target.optString("message", target.optString("error", "There is nowhere to open that.")))
        }
    }

    /** As it was last read: its text or its PDF. */
    fun open(entry: Kept) = open(entry.target, library.lastRead(entry.key)?.mode ?: entry.mode)

    fun follow(kind: String, value: String, words: String) {
        if (kind == "unit-entry") {
            push(UnitPage(this, value, "", "Contents"))
            return
        }
        launch { open(Engine.follow(kind, value, words)) }
    }

    /** Opens the citation in *words*, or searches for them. */
    fun lookUp(words: String) {
        val asked = words.replace(Regex("\\s+"), " ").trim()
        launch {
            val target = Engine.resolve(asked)
            if (target != null) open(target)
            else {
                close(all = true)
                tab = Tab.SEARCH
                search.type(asked.take(200))
                search.go()
            }
        }
    }

    /** The cases citing the one *page* shows. */
    fun openCiting(page: CasePage) = push(CitingPage(this, page.target.getJSONObject("ref"), page.title))

    private fun push(page: Page) {
        pages += page
        // The readers furthest back are made again when come back to.
        for (old in pages.dropLast(LIVE_PAGES)) old.dropWebs()
    }

    fun replace(page: Page, target: JSONObject) {
        val index = pages.indexOf(page)
        if (index < 0) return       // closed meanwhile
        pages.removeAt(index)
        open(target)
    }

    fun close(all: Boolean = false) {
        if (pages.isEmpty()) return
        // Not removeLast(): on older phones the list has none (Kotlin KT-71375).
        do pages.removeAt(pages.lastIndex).dropWebs() while (all && pages.isNotEmpty())
        library.saveMoves()
    }

    /** The activity is going: its web views go with it. */
    fun leave() {
        askWhere = null
        for (page in pages) page.dropWebs()
        context = null
    }

    fun look() {
        for (page in pages) when (page) {
            is CasePage -> page.look()
            is StatutePage -> page.look()
            is UnitPage -> page.look()
            is PdfPage -> page.look()
            else -> {}
        }
    }

    // -- What is done with them ---------------------------------------------

    fun toggleBookmark(page: ReadPage) {
        if (page.key.isEmpty()) return
        val was = library.isBookmarked(page.key)
        library.toggleBookmark(page.kept())
        say(if (was) "Bookmark removed" else "Bookmarked")
    }

    fun removeBookmark(entry: Kept) {
        val index = library.bookmarks.indexOf(entry)
        library.toggleBookmark(entry)
        say("Bookmark removed", "Undo") { library.restoreBookmark(entry, index) }
    }

    /** Copies the citation of what *cited* describes, after the *passage*
     *  selected in it if there is one: the name in italics, where what it is
     *  pasted into has them. */
    fun copy(cited: JSONObject, passage: JSONObject? = null) {
        launch {
            val made = Engine.copied(cited, passage)
            if (made.has("error")) say(made.getString("error"))
            else copy(ClipData.newHtmlText("GetCases", made.getString("plain"), made.getString("html")))
        }
    }

    fun copy(text: String) = copy(ClipData.newPlainText("GetCases", text))

    private fun copy(clip: ClipData) {
        getApplication<Application>().getSystemService(ClipboardManager::class.java).setPrimaryClip(clip)
        // Since Android 13 the phone shows what was copied itself.
        if (Build.VERSION.SDK_INT < 33) say("Copied")
    }

    fun share(text: String) = send(Intent(Intent.ACTION_SEND).setType("text/plain")
        .putExtra(Intent.EXTRA_TEXT, text))

    /** A file to be sent or saved, named for what it is. */
    private suspend fun outgoing(title: String, ending: String): File = withContext(Dispatchers.IO) {
        val folder = File(getApplication<Application>().cacheDir, "shared")
        folder.deleteRecursively()
        folder.mkdirs()
        File(folder, title.replace(Regex("""[\\/:*?"<>|\s]+"""), " ").trim().trimEnd('.').take(120) + ".$ending")
    }

    /** Sends a scan as a file named for its case. */
    fun share(file: File, title: String) = pass(file, title, save = false)
    fun save(file: File, title: String) = pass(file, title, save = true)

    private fun pass(file: File, title: String, save: Boolean) {
        launch {
            val copy = outgoing(title, "pdf")
            withContext(Dispatchers.IO) { file.copyTo(copy) }
            deliver(copy, TextFormat.PDF.mime, save)
        }
    }

    /** Writes a text out as the kind of file chosen, and sends or saves it. */
    fun send(text: TextToSend, save: Boolean) {
        val format = choices.textFormat
        val on = context ?: return
        sending = null
        say("Making the ${format.label}…")
        launch {
            val file = outgoing(text.title, format.ending)
            if (writeText(on, text, format, file)) {
                messages.currentSnackbarData?.dismiss()
                deliver(file, format.mime, save)
            } else say("The ${format.label} could not be made.")
        }
    }

    private fun deliver(file: File, mime: String, save: Boolean) {
        if (save) {
            saving = file
            askWhere?.invoke(Intent(Intent.ACTION_CREATE_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE)
                .setType(mime).putExtra(Intent.EXTRA_TITLE, file.name))
            return
        }
        val uri = FileProvider.getUriForFile(getApplication(), "com.getcases.android.files", file)
        send(Intent(Intent.ACTION_SEND).setType(mime).putExtra(Intent.EXTRA_STREAM, uri)
            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
            .apply { clipData = ClipData.newRawUri(file.name, uri) })
    }

    /** The reader has said where the file is to go, or, with null, not to. */
    fun saveAt(uri: Uri?) {
        val file = saving ?: return
        saving = null
        if (uri == null) return
        launch {
            val well = withContext(Dispatchers.IO) {
                try {
                    getApplication<Application>().contentResolver.openOutputStream(uri, "wt")!!
                        .use { out -> file.inputStream().use { it.copyTo(out) } }
                    true
                } catch (e: Exception) {
                    android.util.Log.e("GetCases", "save", e)
                    false
                }
            }
            say(if (well) "Saved" else "It could not be saved there.")
        }
    }

    private fun send(intent: Intent) {
        context?.startActivity(Intent.createChooser(intent, null))
    }

    fun browse(url: String) {
        val uri = Uri.parse(url)
        if (uri.scheme != "https" && uri.scheme != "http") return
        try {
            context?.startActivity(Intent(Intent.ACTION_VIEW, uri))
        } catch (_: android.content.ActivityNotFoundException) {
            say("There is no browser to open that in.")
        }
    }

    fun say(text: String, action: String? = null, act: () -> Unit = {}) {
        launch {
            messages.currentSnackbarData?.dismiss()
            if (messages.showSnackbar(text, action, withDismissAction = false) == SnackbarResult.ActionPerformed) act()
        }
    }

    private companion object { const val LIVE_PAGES = 6 }
}

/** The line typed and the cases it finds. */
class SearchState(private val app: AppState) {
    var query by mutableStateOf("")
        private set
    /** What the line, still being typed, most likely means. */
    var suggestions by mutableStateOf(emptyList<JSONObject>())
        private set
    /** What the line opens when it is a citation. */
    var cited by mutableStateOf<JSONObject?>(null)
        private set
    /** The cases found for [asked], or null before a search. */
    var results by mutableStateOf<List<JSONObject>?>(null)
        private set
    var asked by mutableStateOf("")
        private set
    var searching by mutableStateOf(false)
        private set
    var note by mutableStateOf("")
        private set
    private var typing: Job? = null
    private var turn = 0

    fun type(text: String) {
        query = text
        results = null
        note = ""
        turn++
        searching = false
        typing?.cancel()
        if (text.isBlank()) {
            suggestions = emptyList()
            cited = null
            return
        }
        typing = app.launch {
            delay(60)
            suggestions = Engine.suggest(text.trim())
            cited = Engine.resolve(text.trim())
        }
    }

    /** The line is entered: opens the citation it is, or searches. */
    fun go() {
        val line = query.trim()
        if (line.isEmpty()) return
        typing?.cancel()
        val mine = ++turn
        app.launch {
            val target = Engine.resolve(line)
            if (mine != turn) return@launch
            if (target != null) { cited = target; app.open(target); return@launch }
            asked = line
            results = emptyList()
            searching = true
            note = ""
            try {
                Engine.search(line, object : RowSink {
                    override fun rows(json: String) {
                        val found = JSONArray(json).objects()
                        app.launch { if (mine == turn) results = found }
                    }
                    override fun note(text: String) { app.launch { if (mine == turn) note = text } }
                })
            } catch (e: com.chaquo.python.PyException) {
                if (mine == turn) note = "The search went wrong: ${e.message?.lineSequence()?.last()}"
            }
            if (mine == turn) searching = false
        }
    }
}

/** The Supreme Court's latest opinions, or those of a term. */
class CourtState(private val app: AppState) {
    var opinions by mutableStateOf(emptyList<JSONObject>())
        private set
    var orders by mutableStateOf(emptyList<JSONObject>())
        private set
    var loading by mutableStateOf(false)
        private set
    var error by mutableStateOf("")
        private set
    /** The term shown, in two digits; 0 for the latest of them all. */
    var term by mutableStateOf(0)
        private set
    var thisTerm by mutableStateOf(0)
        private set
    private var at = 0L

    /** The tab is come to: read again if it has been a while. */
    fun shown() {
        if (!loading && System.currentTimeMillis() - at > 15 * 60_000) load()
    }

    fun choose(term: Int) {
        this.term = term
        opinions = emptyList()
        orders = emptyList()
        load()
    }

    fun load() {
        val wanted = term
        loading = true
        error = ""
        app.launch {
            if (thisTerm == 0) thisTerm = Engine.currentTerm()
            if (wanted == 0 && opinions.isEmpty()) Engine.keptOpinions()?.let { if (term == 0) take(it) }
            val got = if (wanted == 0) Engine.recentOpinions() else Engine.termOpinions(wanted)
            if (wanted != term) return@launch
            loading = false
            if (got.has("error")) error = got.getString("error")
            else { take(got); at = System.currentTimeMillis() }
        }
    }

    private fun take(got: JSONObject) {
        opinions = got.optJSONArray("opinions")?.objects().orEmpty()
        orders = got.optJSONArray("orders")?.objects().orEmpty()
    }
}
