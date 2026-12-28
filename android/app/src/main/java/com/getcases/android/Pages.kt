package com.getcases.android

import android.content.Context
import android.net.Uri
import android.webkit.WebView
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import kotlinx.coroutines.Job
import kotlinx.coroutines.launch
import org.json.JSONArray
import org.json.JSONObject
import java.io.File

/** One of the things opened over the tabs, one on top of another. */
sealed class Page(protected val app: AppState) {
    val id = ++made
    abstract val title: String

    /** Lets go of what it shows, which it can show again. */
    open fun dropWebs() {}

    /** Back on top of the others, or first opened. */
    open fun shown() {}

    private companion object { var made = 0 }
}

class SettingsPage(app: AppState) : Page(app) { override val title = "Settings" }

/** A link whose place is asked for before it can be opened. */
class LookUpPage(app: AppState, private val kind: String, private val value: String) : Page(app) {
    override val title = "Looking it up…"
    init {
        app.launch {
            val target = Engine.lookUp(kind, value)
            app.replace(this@LookUpPage, target)
        }
    }
}

/** A page read in a [ReaderWeb]: it can be searched, kept and shared. */
abstract class ReadPage(app: AppState) : Page(app), ReaderEvents {
    var step by mutableStateOf("")
    /** How much has come of what is being fetched, 0 to 1, or null. */
    var progress by mutableStateOf<Float?>(null)
    var error by mutableStateOf("")
    var finding by mutableStateOf<String?>(null)
    /** Which match is shown, and of how many. */
    var hits by mutableStateOf(0 to 0)

    /** What it is kept under and opened by; "" until known. */
    open val key: String get() = ""
    abstract val target: JSONObject
    abstract val detail: String
    /** The web view on screen, or null. */
    abstract fun web(context: Context): ReaderWeb?
    /** Its page on the web. */
    open val url: String get() = ""

    open fun kept() = Kept(key, title, detail, target, System.currentTimeMillis())

    protected val listener = object : Listener {
        override fun step(text: String) { app.launch { step = text; progress = null } }
        override fun received(done: Int, total: Int) {
            app.launch { progress = if (total > 0) done / total.toFloat() else null }
        }
    }

    override fun follow(kind: String, value: String, words: String) = app.follow(kind, value, words)
    override fun lookUp(words: String) = app.lookUp(words)
    override fun found(which: Int, of: Int) { hits = which to of }

    protected fun textWeb(context: Context): ReaderWeb = ReaderWeb(context, this).also { web ->
        web.setFindListener { which, of, _ -> hits = (if (of > 0) which + 1 else 0) to of }
    }
    protected fun WebView.drop() { (parent as? android.view.ViewGroup)?.removeView(this); destroy() }

    /** Whether what is on screen is a scan, whose words pdf.js finds. */
    open val onScan: Boolean get() = false

    fun find(words: String) {
        finding = words
        val web = app.context?.let(::web) ?: return
        if (onScan) web.call("find", words) else if (words.isBlank()) { web.clearMatches(); hits = 0 to 0 }
        else web.findAllAsync(words)
    }
    fun findNext(forward: Boolean) {
        val web = app.context?.let(::web) ?: return
        if (onScan) web.call("findNext", if (forward) 1 else -1) else web.findNext(forward)
    }
    fun endFind() {
        find("")
        finding = null
    }
}

/** A writing in an opinion: the Court's, a dissent. */
class Part(val id: String, val kind: String, val writer: String, val role: String) {
    /** Who wrote it, or what it is where nobody is named. */
    val name get() = writer.ifEmpty { role }
}

class CasePage(app: AppState, var ref: JSONObject, mode: String = "") : ReadPage(app) {
    private var text by mutableStateOf<JSONObject?>(null)
    var scan by mutableStateOf<JSONObject?>(null)
        private set
    private var described by mutableStateOf(JSONObject())
    /** "text" or "scan". */
    var mode by mutableStateOf(mode.ifEmpty {
        // A slip opinion is the Court's own PDF until a report has it.
        if (app.choices.scanFirst || ref.has("pdf")) "scan" else "text"
    })
        private set
    var parts by mutableStateOf(emptyList<Part>())
        private set
    private var partRead by mutableStateOf("")
    /** The writing being read; over the caption, the first. */
    val part: Part? get() = parts.find { it.id == partRead } ?: parts.firstOrNull()
    /** What Oyez has of it, once it has answered. */
    var oyez by mutableStateOf<Oyez?>(null)
        private set
    private var oyezAsked = false
    var showOyez by mutableStateOf(false)
    var scanPage by mutableStateOf(0 to 0)
        private set
    private var place = ""
    private var textWeb: ReaderWeb? = null
    private var scanWeb: ReaderWeb? = null
    private val loads = mutableMapOf<String, Job>()

    override var key by mutableStateOf("")
        private set
    private val whole get() = described.optString("title").ifEmpty {
        listOf(ref.optString("name"), ref.optString("cite")).filter { it.isNotEmpty() }.joinToString(", ")
    }
    private val halves get() = Regex("""^(.*?), (\d.*|No\. .*)$""").find(whole)
    override val title get() = halves?.groupValues?.get(1) ?: whole
    override val detail get() = halves?.groupValues?.get(2).orEmpty()
    /** Without the page a citation gave: come back to, it opens where it was
     *  left. */
    override val target get() = JSONObject().put("type", "case")
        .put("ref", JSONObject(ref.toString()).apply { remove("pin") })
    override val url get() = (if (mode == "scan") scan else text)?.optString("url").orEmpty()
    override val onScan get() = mode == "scan"
    val loading get() = error.isEmpty() && (if (mode == "scan") scan else text) == null
    val scotus get() = described.optJSONObject("ref")?.optString("court") == "scotus"
    /** Where what is on screen is from. */
    val source get() = if (mode == "scan") scan?.optString("url").orEmpty().let { if (it.isEmpty()) "" else it.host() }
        else text?.optString("source").orEmpty()
    val scanFile get() = scan?.optString("path")?.let(::File)

    init { load() }

    override fun kept() = Kept(key, title, detail, target, System.currentTimeMillis(), mode, place,
        if (scanPage.second > 0) scanPage.first else -1)

    fun show(wanted: String) {
        if (wanted == mode) return
        if (finding != null) endFind()
        mode = wanted
        error = ""
        load()
        if (key.isNotEmpty()) app.library.moved(key) { it.copy(mode = wanted) }
    }

    fun again() {
        error = ""
        if (mode == "scan") { scan = null; scanWeb?.drop(); scanWeb = null }
        else { text = null; textWeb?.drop(); textWeb = null }
        load(again = true)
    }

    private fun load(again: Boolean = false) {
        val wanted = mode
        if ((if (wanted == "scan") scan else text) != null || loads[wanted]?.isActive == true) return
        step = ""
        progress = null
        loads[wanted] = app.launch {
            val answer = if (wanted == "scan") Engine.caseScan(ref, listener)
                else Engine.caseText(ref, again, listener)
            if (answer.has("error")) {
                if (mode == wanted) error = answer.getString("error")
                return@launch
            }
            described = answer
            // What was learned of the case, with the page the citation gave.
            ref = answer.getJSONObject("ref").apply {
                for (name in ref.keys()) if (!has(name)) put(name, ref.get(name))
            }
            if (key.isEmpty()) {
                key = answer.getString("key")
                app.library.opened(kept())
            }
            if (!oyezAsked || again) {
                oyezAsked = true
                app.launch { Engine.oyez(ref, again)?.let { oyez = Oyez(it) } }
            }
            val last = app.library.lastRead(key)
            if (wanted == "scan") {
                val pinned = ref.has("pin") && answer.optInt("page") > 0
                scanPage = (if (pinned || last == null || last.scanPage < 0) answer.optInt("page")
                    else last.scanPage) to 0
                scan = answer
            } else {
                val pin = ref.optString("pin").takeWhile(Char::isDigit)
                place = if (pin.isNotEmpty() && answer.optBoolean("cited_pages")) ReaderWeb.PAGE + pin
                    else last?.textPlace.orEmpty()
                parts = answer.getJSONArray("sections").objects()
                    .filter { it.optString("kind") != "header" }
                    .map { Part(it.getString("id"), it.optString("kind"), it.optString("writer"),
                        it.optString("role").ifEmpty { it.getString("label") }) }
                text = answer
                if (answer.has("links")) putInLinks(answer)
            }
        }
    }

    /** A long opinion is shown before its citations are read: here they come. */
    private fun putInLinks(answer: JSONObject) = app.launch {
        val got = Engine.caseLinks(answer.getString("links"))
        if (text !== answer || !got.has("html")) return@launch
        answer.put("html", got.getString("html"))
        textWeb?.relink(got.getJSONArray("changed").toString())
    }

    /** What is saved or shared of the text on screen. */
    fun toSend() = text?.let { TextToSend(it.getString("html"), citation()) }

    override fun web(context: Context): ReaderWeb? = if (mode == "scan") {
        scanWeb ?: scan?.let { answer ->
            ReaderWeb(context, this).also {
                scanWeb = it
                it.showScan(File(answer.getString("path")), scanPage.first, app.dark)
            }
        }
    } else {
        textWeb ?: text?.let { answer ->
            textWeb(context).also {
                textWeb = it
                it.showText(answer.getString("html"), app.dark, app.choices.textSize, place, "")
            }
        }
    }

    override fun dropWebs() {
        textWeb?.drop(); textWeb = null
        scanWeb?.drop(); scanWeb = null
    }

    fun look() { for (web in listOfNotNull(textWeb, scanWeb)) web.look(app.dark, app.choices.textSize) }

    fun go(part: Part) { textWeb?.call("go", part.id) }

    override fun textAt(place: String) {
        if (place.isEmpty()) return
        this.place = place
        app.library.moved(key) { it.copy(textPlace = place) }
    }

    override fun partAt(id: String) { partRead = id }

    override fun scanAt(page: Int, pages: Int) {
        scanPage = page to pages
        app.library.moved(key) { it.copy(scanPage = page) }
    }

    override fun failed(why: String) { error = "This scan could not be shown: $why" }

    /** The case's citation, with the *pin* cited in it. */
    fun citation(pin: String = ""): String {
        val before = described.optString("before").ifEmpty { whole }
        val after = described.optString("after")
        return before + (if (pin.isEmpty()) "" else ", $pin") + (if (after.isEmpty()) "" else " $after")
    }

    override fun cite(selection: JSONObject) {
        val answer = text
        var pin = ""
        if (mode == "text" && answer?.optBoolean("cited_pages") == true) {
            // Before the first number set in the text is the case's first page.
            val first = answer.optInt("first_page").takeIf { it > 0 }?.toString().orEmpty()
            pin = pageRange(
                selection.optString("from").ifEmpty { first }, selection.optString("to").ifEmpty { first })
        }
        val notes = when (selection.optInt("notes")) {
            0 -> ""
            1 -> " (footnote omitted)"
            else -> " (footnotes omitted)"
        }
        app.copy("${quoted(selection.getString("text"))} ${citation(pin)}$notes.")
    }
}

/** "153–54": the pages of a passage, as the Bluebook writes them. */
internal fun pageRange(from: String, to: String): String {
    if (from.isEmpty() || to.isEmpty() || from == to) return from
    if (from.length != to.length || from.length < 3) return "$from–$to"
    val same = from.commonPrefixWith(to).length.coerceAtMost(from.length - 2)
    return "$from–${to.drop(same)}"
}

/** *text* in quotation marks, its own turned to single ones. */
internal fun quoted(text: String): String =
    if ("\n\n" in text) text + "\n\n"
    else "“" + text.replace('“', '‘').replace('”', '’') + "”"

class StatutePage(app: AppState, val kind: String, spec: String, label: String) : ReadPage(app) {
    var spec = spec
        private set
    private var answer by mutableStateOf<JSONObject?>(null)
    private var label by mutableStateOf(label)
    /** The sections on either side, "" where there is none. */
    var around by mutableStateOf(listOf("", ""))
        private set
    /** Where it is looked for on the web, when it cannot be shown here. */
    var browse by mutableStateOf("")
        private set
    private var place = ""
    private var web: ReaderWeb? = null

    override val key get() = answer?.optString("key").orEmpty()
    override val title get() = answer?.optString("label") ?: label
    override val detail get() = answer?.optString("heading").orEmpty().trimEnd('.')
        .replace(Regex("""^(\[?§+\s*\S+|Rule \S+)\s*"""), "")
    override val target get() = JSONObject().put("type", "statute").put("kind", kind)
        .put("spec", answer?.optString("spec") ?: spec).put("label", title)
    override val url get() = answer?.optString("url").orEmpty()
    val loading get() = answer == null && error.isEmpty()
    val note get() = answer?.optString("source_note").orEmpty()
    /** The units it is in, the largest first: address and label. */
    val crumbs: List<Pair<String, String>> get() = answer?.optJSONArray("crumbs")?.pairs().orEmpty()
    val section get() = spec.substringAfter(':').substringBeforeLast(':')

    init { load() }

    override fun kept() = super.kept().copy(textPlace = place)

    fun again() { error = ""; load() }

    /** The section before or after, in this one's place. */
    fun turnTo(other: String) {
        if (other.isEmpty()) return
        if (finding != null) endFind()
        dropWebs()
        spec = other
        label = "…"
        answer = null
        around = listOf("", "")
        place = ""
        load()
    }

    private fun load() {
        val asked = spec
        app.launch {
            val got = Engine.statute(kind, asked)
            if (asked != spec) return@launch
            if (got.has("error")) {
                error = got.getString("error")
                browse = got.optString("browse")
                return@launch
            }
            if (got.optString("target").isEmpty()) {
                place = app.library.lastRead(got.getString("key"))?.textPlace.orEmpty()
            }
            answer = got
            app.library.opened(kept())
            val pair = Engine.neighbors(kind, asked)
            if (asked == spec) around = pair
        }
    }

    override fun web(context: Context): ReaderWeb? = web ?: answer?.let { got ->
        textWeb(context).also {
            web = it
            it.showText(got.getString("html"), app.dark, app.choices.textSize, place, got.optString("target"))
        }
    }

    override fun dropWebs() { web?.drop(); web = null }
    fun look() { web?.look(app.dark, app.choices.textSize) }

    override fun textAt(place: String) {
        if (place.isEmpty()) return
        this.place = place
        app.library.moved(key) { it.copy(textPlace = place) }
    }

    /** Its citation, to the subdivision *path*: "29 C.F.R. § 1614.105(a) (2026)". */
    fun citation(path: String = ""): String {
        val whole = answer?.optString("cite").orEmpty().ifEmpty { title }
        val dated = Regex("""^(.*?)( \([^()]*\))$""").find(whole) ?: return whole + path
        return dated.groupValues[1] + path + dated.groupValues[2]
    }

    override fun cite(selection: JSONObject) =
        app.copy("${quoted(selection.getString("text"))} ${citation(selection.optString("path"))}.")

    fun toSend() = answer?.let { TextToSend(it.getString("html"), citation()) }
}

/** A table of contents: a title of the Code, a part of the C.F.R., a set of rules. */
class UnitPage(app: AppState, private val address: String, private val here: String, label: String) : ReadPage(app) {
    private var answer by mutableStateOf<JSONObject?>(null)
    private var web: ReaderWeb? = null
    private var place = ""
    private val label = label
    override val title get() = answer?.optString("label")?.ifEmpty { null } ?: label
    override val detail get() = answer?.optString("heading").orEmpty()
    override val target = JSONObject()
    override val url get() = answer?.optString("url").orEmpty()
    val loading get() = answer == null && error.isEmpty()
    val crumbs: List<Pair<String, String>> get() = answer?.optJSONArray("crumbs")?.pairs().orEmpty()

    init { load() }

    fun again() { error = ""; load() }

    private fun load() {
        app.launch {
            val got = Engine.unit(address, here)
            if (got.has("error")) error = got.getString("error") else answer = got
        }
    }

    override fun web(context: Context): ReaderWeb? = web ?: answer?.let { got ->
        textWeb(context).also {
            web = it
            it.showText(got.getString("html"), app.dark, app.choices.textSize, place, if (place.isEmpty()) "here" else "")
        }
    }
    override fun dropWebs() { web?.drop(); web = null }
    fun look() { web?.look(app.dark, app.choices.textSize) }
    override fun textAt(place: String) { this.place = place }
    override fun cite(selection: JSONObject) = app.copy(selection.getString("text"))
}

/** A PDF of the web's: the Statutes at Large, the Federal Register, or a *case*
 *  in the English Reports, as mobile_app.py names one. */
class PdfPage(app: AppState, override val url: String, override val title: String, private val case: JSONObject? = null) :
    ReadPage(app) {
    private var answer by mutableStateOf<JSONObject?>(null)
    private var web: ReaderWeb? = null
    var at by mutableStateOf(0 to 0)
        private set
    override val key get() = "pdf:$url"
    override val detail = case?.getString("detail").orEmpty()
    override val target: JSONObject = if (case == null) JSONObject().put("type", "pdf").put("url", url).put("title", title)
        else JSONObject().put("type", "engrep").put("case", JSONObject(case.toString()).put("page", 0).put("mark", ""))
    /** Its citation, for a case. */
    val citation = case?.run { "${getString("before")} ${getString("after")}" }
    private val pinned = case != null && (case.optInt("page") > 0 || case.optString("mark").isNotEmpty())
    override val onScan = true
    val loading get() = answer == null && error.isEmpty()
    val file get() = answer?.optString("path")?.let(::File)

    init { load() }

    override fun kept() = super.kept().copy(scanPage = if (at.second > 0) at.first else -1)

    fun again() { error = ""; load() }

    private fun load() {
        app.launch {
            val got = if (case == null) Engine.pdf(url, listener) else app.commonLii.scan(case, listener)
            if (got.has("error")) { error = got.getString("error"); return@launch }
            at = (app.library.lastRead(key)?.scanPage?.takeIf { it >= 0 && !pinned }
                ?: (case ?: got).optInt("page")) to 0
            app.library.opened(kept())
            answer = got
        }
    }

    override fun web(context: Context): ReaderWeb? = web ?: answer?.let { got ->
        ReaderWeb(context, this).also {
            web = it
            // Come back to, it is where it was left and not at the page cited.
            it.showScan(File(got.getString("path")), at.first, app.dark,
                case?.optString("mark").orEmpty().takeIf { at.second == 0 }.orEmpty())
        }
    }
    override fun dropWebs() { web?.drop(); web = null }
    fun look() { web?.look(app.dark, app.choices.textSize) }
    override fun scanAt(page: Int, pages: Int) {
        at = page to pages
        app.library.moved(key) { it.copy(scanPage = page) }
    }
    override fun failed(why: String) { error = "This file could not be shown: $why" }
    override fun cite(selection: JSONObject) = app.copy("${quoted(selection.getString("text"))} ${citation ?: title}.")
}

private fun JSONArray.pairs() = List(length()) { getJSONArray(it).let { p -> p.getString(0) to p.getString(1) } }

/** The page number of the PDF an address opens at is no part of its name. */
internal fun String.host(): String = Uri.parse(this).host.orEmpty().removePrefix("www.")
