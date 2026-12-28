package com.getcases.android

import android.content.Context
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.util.concurrent.Executors

/** Something kept to be opened again: a case, a section or a PDF. */
data class Kept(
    val key: String,
    val title: String,
    val detail: String,
    /** What opens it (see mobile_app.py's targets). */
    val target: JSONObject,
    val at: Long,
    /** Where the reader was: "text" or "scan", and the place in each. */
    val mode: String = "",
    val textPlace: String = "",
    val scanPage: Int = -1,
) {
    fun json(): JSONObject = JSONObject().put("key", key).put("title", title).put("detail", detail)
        .put("target", target).put("at", at).put("mode", mode).put("textPlace", textPlace).put("scanPage", scanPage)

    companion object {
        fun of(o: JSONObject) = Kept(
            o.getString("key"), o.getString("title"), o.optString("detail"), o.getJSONObject("target"),
            o.optLong("at"), o.optString("mode"), o.optString("textPlace"), o.optInt("scanPage", -1),
        )
    }
}

/** The reader's bookmarks and history, each the latest first, kept in the
 *  app's own files.  Changed on the main thread, written behind it. */
class Library(context: Context) {
    private val folder = File(context.filesDir, "library").apply { mkdirs() }
    private val writer = Executors.newSingleThreadExecutor()
    private var moves = false

    var bookmarks by mutableStateOf(read("bookmarks"))
        private set
    var history by mutableStateOf(read("history"))
        private set

    fun isBookmarked(key: String) = bookmarks.any { it.key == key }

    fun toggleBookmark(entry: Kept) {
        bookmarks = if (isBookmarked(entry.key)) bookmarks.filter { it.key != entry.key }
            else listOf(entry.copy(at = System.currentTimeMillis())) + bookmarks
        write("bookmarks", bookmarks)
    }

    fun restoreBookmark(entry: Kept, index: Int) {
        if (isBookmarked(entry.key)) return
        bookmarks = bookmarks.toMutableList().apply { add(index.coerceIn(0, size), entry) }
        write("bookmarks", bookmarks)
    }

    /** What was last read of *key*, to go back to its place. */
    fun lastRead(key: String): Kept? = history.firstOrNull { it.key == key }

    fun opened(entry: Kept) {
        val before = lastRead(entry.key)
        val now = entry.copy(
            at = System.currentTimeMillis(),
            textPlace = entry.textPlace.ifEmpty { before?.textPlace.orEmpty() },
            scanPage = if (entry.scanPage >= 0) entry.scanPage else before?.scanPage ?: -1,
        )
        history = (listOf(now) + history.filter { it.key != entry.key }).take(MOST_HISTORY)
        write("history", history)
    }

    /** The place in *key* has changed: kept at the next [saveMoves]. */
    fun moved(key: String, change: (Kept) -> Kept) {
        val index = history.indexOfFirst { it.key == key }
        if (index < 0) return
        val now = change(history[index])
        if (now == history[index]) return
        history = history.toMutableList().apply { this[index] = now }
        moves = true
    }

    /** The app is left, or a page closed: where each was is written down. */
    fun saveMoves() {
        if (moves) write("history", history)
        moves = false
    }

    fun forget(key: String) {
        history = history.filter { it.key != key }
        write("history", history)
    }

    fun clearHistory() {
        history = emptyList()
        write("history", history)
    }

    private fun file(name: String) = File(folder, "$name.json")

    private fun read(name: String): List<Kept> = try {
        val file = file(name)
        if (file.exists()) JSONArray(file.readText()).objects().map(Kept::of) else emptyList()
    } catch (e: Exception) {
        // Set aside, not written over: it is the reader's.
        android.util.Log.e("GetCases", "reading $name", e)
        file(name).renameTo(File(folder, "$name.unread.json"))
        emptyList()
    }

    private fun write(name: String, entries: List<Kept>) {
        writer.execute { save(name, entries) }
    }

    private fun save(name: String, entries: List<Kept>) {
        val part = File(folder, "$name.part")
        part.writeText(JSONArray(entries.map(Kept::json)).toString())
        part.renameTo(file(name))
    }

    private companion object { const val MOST_HISTORY = 1000 }
}

/** What the reader has set. */
class Choices(context: Context) {
    private val kept = context.getSharedPreferences("choices", Context.MODE_PRIVATE)

    var textSize by mutableStateOf(kept.getInt("textSize", 17))
        private set
    /** "", "light" or "dark": the phone's own when "". */
    var theme by mutableStateOf(kept.getString("theme", "")!!)
        private set
    /** Whether a case opens as its scan rather than its text. */
    var scanFirst by mutableStateOf(kept.getBoolean("scanFirst", false))
        private set

    /** The kind of file a text was last saved or shared as. */
    private var format by mutableStateOf(TextFormat.entries.firstOrNull { it.name == kept.getString("format", "") }
        ?: TextFormat.PDF)
    var textFormat
        get() = format
        set(value) { format = value; kept.edit().putString("format", value.name).apply() }

    fun useTextSize(size: Int) { textSize = size; kept.edit().putInt("textSize", size).apply() }
    fun useTheme(name: String) { theme = name; kept.edit().putString("theme", name).apply() }
    fun openScanFirst(on: Boolean) { scanFirst = on; kept.edit().putBoolean("scanFirst", on).apply() }
}
