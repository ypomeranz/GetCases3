package com.getcases.android

import com.chaquo.python.PyException
import com.chaquo.python.PyObject
import com.chaquo.python.Python
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.asCoroutineDispatcher
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.util.concurrent.Executors

/** The rows of a JSON array of objects. */
fun JSONArray.objects(): List<JSONObject> = List(length()) { getJSONObject(it) }

/** What a load says it is doing: called by Python, on whichever thread. */
interface Listener {
    fun step(text: String)
    fun received(done: Int, total: Int)
}

/** Takes the rows of a search as its sources answer. */
interface RowSink {
    fun rows(json: String)
    fun note(text: String)
}

/** The desktop app's own code, through src/main/python/mobile_app.py. */
object Engine {
    private val ready = CompletableDeferred<PyObject>()
    /** Suggestions are asked for one at a time, behind each other. */
    private val typing = Executors.newSingleThreadExecutor().asCoroutineDispatcher()

    suspend fun start(web: ScholarWeb, recent: String) = withContext(Dispatchers.IO) {
        if (ready.isCompleted) return@withContext
        val module = Python.getInstance().getModule("mobile_app")
        module.callAttr("start", web)
        ready.complete(module)
        module.callAttr("warm", recent)
    }

    private suspend fun ask(name: String, vararg args: Any?): PyObject? {
        val module = ready.await()
        return withContext(Dispatchers.IO) { module.callAttr(name, *args) }
    }

    /** What *name* answers, or an "error" to show in its place. */
    private suspend fun answer(name: String, vararg args: Any?): JSONObject = try {
        JSONObject(ask(name, *args).toString())
    } catch (e: PyException) {
        android.util.Log.e("GetCases", name, e)
        JSONObject().put("error", "Something went wrong: ${e.message?.lineSequence()?.last()}")
    }

    suspend fun suggest(text: String): List<JSONObject> {
        val module = ready.await()
        return withContext(typing) { JSONArray(module.callAttr("suggest", text).toString()).objects() }
    }

    /** What *text* opens when it is a citation, else null. */
    suspend fun resolve(text: String): JSONObject? {
        val module = ready.await()
        val found = withContext(typing) { module.callAttr("resolve", text).toString() }
        return if (found.isEmpty()) null else JSONObject(found)
    }

    suspend fun search(query: String, sink: RowSink) { ask("search", query, sink) }

    suspend fun follow(kind: String, value: String, words: String) = answer("follow", kind, value, words)
    suspend fun lookUp(kind: String, value: String) = answer("look_up", kind, value)
    suspend fun caseText(ref: JSONObject, again: Boolean, listener: Listener) =
        answer("case_text", ref.toString(), again, listener)
    /** The links of a long opinion, found after it is shown. */
    suspend fun caseLinks(links: String) = answer("case_links", links)
    /** The citation of what *cited* describes, with the *passage* it is of, to
     *  be copied: "plain" and "html". */
    suspend fun copied(cited: JSONObject, passage: JSONObject?) =
        answer("copied", cited.toString(), passage?.toString().orEmpty())
    suspend fun wordDocument(html: String, title: String, to: java.io.File): Boolean = try {
        ask("word_document", html, title, to.path)
        true
    } catch (e: PyException) {
        android.util.Log.e("GetCases", "word_document", e)
        false
    }
    suspend fun keptScan(url: String): String = ask("kept_scan", url).toString()
    suspend fun keepScan(url: String, path: String): String = ask("keep_scan", url, path).toString()
    suspend fun caseScan(ref: JSONObject, listener: Listener) = answer("case_scan", ref.toString(), listener)
    /** What Oyez has of a Supreme Court case, or null. */
    suspend fun oyez(ref: JSONObject, again: Boolean): JSONObject? =
        answer("case_oyez", ref.toString(), again).takeIf { it.has("url") }
    /** The pages there are on a Supreme Court case's docket: each a name and an address. */
    suspend fun docket(ref: JSONObject, again: Boolean): List<Pair<String, String>> =
        answer("case_docket", ref.toString(), again).optJSONArray("links")?.objects().orEmpty()
            .map { it.getString("label") to it.getString("url") }
    /** A page of the cases citing a case, as *asked* for. */
    suspend fun citingCases(ref: JSONObject, asked: JSONObject) =
        answer("citing_cases", ref.toString(), asked.toString())
    /** What those cases say became of it: *tell* is told on Python's own
     *  thread, as each source answers. */
    suspend fun citingWarnings(ref: JSONObject, again: Boolean, tell: (JSONObject) -> Unit) {
        answer("citing_warnings", ref.toString(), again, object : RowSink {
            override fun rows(json: String) = tell(JSONObject(json))
            override fun note(text: String) {}
        })
    }
    /** The file of a Justice's picture, or null. */
    suspend fun portrait(url: String): File? = try {
        ask("portrait", url).toString().let { if (it.isEmpty()) null else File(it) }
    } catch (_: PyException) { null }
    suspend fun pdf(url: String, listener: Listener) = answer("pdf", url, listener)
    suspend fun statute(kind: String, spec: String) = answer("statute", kind, spec)
    suspend fun neighbors(kind: String, spec: String): List<String> {
        val pair = JSONArray(ask("neighbors", kind, spec).toString())
        return List(pair.length()) { pair.getString(it) }
    }
    suspend fun unit(address: String, here: String) = answer("unit", address, here)

    /** The latest opinions as they were when last asked for, or null. */
    suspend fun keptOpinions(): JSONObject? =
        ask("recent_opinions", true).toString().let { if (it.isEmpty()) null else JSONObject(it) }
    suspend fun recentOpinions() = answer("recent_opinions")
    suspend fun termOpinions(term: Int) = answer("term_opinions", term)
    suspend fun currentTerm(): Int = ask("current_term")?.toInt() ?: 26

    suspend fun hasToken(): Boolean = ask("has_token")?.toBoolean() ?: false
    suspend fun setToken(token: String): String = ask("set_token", token).toString()
    suspend fun citesByStateNumbers(): Boolean = ask("cites_by_state_numbers")?.toBoolean() ?: false
    suspend fun citeByStateNumbers(on: Boolean) { ask("cite_by_state_numbers", on) }
    suspend fun networkChanged() { ask("network_changed") }
    suspend fun clearKept() { ask("clear_kept") }

    /** For ScholarWeb, on Python's own thread: what a page is. */
    fun pageState(requested: String, url: String, html: String): String =
        Python.getInstance().getModule("mobile_scholar").callAttr("page_state", requested, url, html).toString()
}
