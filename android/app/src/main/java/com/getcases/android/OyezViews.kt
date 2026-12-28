@file:OptIn(ExperimentalMaterial3Api::class)

package com.getcases.android

import android.graphics.BitmapFactory
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.KeyboardArrowRight
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONObject

/** A Justice in a vote; *wrote* is the kind of opinion, "" for none. */
class Justice(said: JSONObject) {
    val name: String = said.getString("name")
    val last: String = said.getString("last")
    val wrote: String = said.optString("wrote")
    val portrait: String = said.optString("portrait")
}

/** How the Justices voted on one of the questions a case decided. */
class Vote(said: JSONObject) {
    val holding: String = said.optString("holding")
    val split: String = said.getString("split")
    val type: String = said.optString("type")
    val winner: String = said.optString("winner")
    val majority = said.getJSONArray("majority").objects().map(::Justice)
    val dissent = said.getJSONArray("dissent").objects().map(::Justice)
    val other = said.getJSONArray("other").objects().map(::Justice)
    /** Who was on which side. */
    val sides get() = listOf(majority, dissent).map { side -> side.map { it.name }.toSet() }
}

/** What Oyez has of a case (mobile_oyez.py's record). */
class Oyez(said: JSONObject) {
    val name: String = said.getString("name")
    val detail = listOf(said.optString("citation"), said.optString("court")).filter { it.isNotEmpty() }.joinToString(" · ")
    val url: String = said.getString("url")
    val votes = said.getJSONArray("votes").objects().map(::Vote)
    /** The vote, when the Justices divided alike on all there was to decide. */
    val vote = votes.firstOrNull()?.takeIf { votes.distinctBy(Vote::sides).size == 1 }
    val authors = said.getJSONArray("authors").objects().groupBy({ it.getString("kind") }, { it.getString("last") })
    /** The summary: each part's heading and its text. */
    val summary = listOf("In brief" to "about", "Facts" to "facts", "Question" to "question", "Conclusion" to "conclusion")
        .map { (heading, key) -> heading to said.optString(key) }.filter { it.second.isNotEmpty() }
    val argued = said.getJSONArray("arguments").length() > 0
}

/** The vote, "5–4", to be touched for who was on each side and what Oyez says
 *  of the case. */
@Composable
fun VoteButton(oyez: Oyez, onClick: () -> Unit) {
    val vote = oyez.vote
    val said = when {
        vote != null -> "Vote ${vote.split}. " + listOf("Majority" to vote.majority, "Dissent" to vote.dissent)
            .filter { it.second.isNotEmpty() }.joinToString(". ") { (side, of) -> "$side: ${of.joinToString { it.last }}" }
        oyez.votes.isNotEmpty() -> "The votes on ${oyez.votes.size} issues"
        else -> "Case summary"
    }
    Surface(onClick, Modifier.semantics { contentDescription = said }, shape = CircleShape,
        color = MaterialTheme.colorScheme.surfaceContainer) {
        Row(Modifier.heightIn(min = 34.dp).padding(start = 14.dp, end = 6.dp).clearAndSetSemantics {},
            Arrangement.spacedBy(4.dp), Alignment.CenterVertically) {
            Text(vote?.split ?: if (oyez.votes.isEmpty()) "Case summary" else "Votes on ${oyez.votes.size} issues",
                style = MaterialTheme.typography.labelLarge)
            Icon(Icons.AutoMirrored.Filled.KeyboardArrowRight, null, Modifier.size(18.dp),
                tint = MaterialTheme.colorScheme.onSurfaceVariant)
        }
    }
}

/** Who voted how, and Oyez's summary of the case. */
@Composable
fun OyezSheet(app: AppState, oyez: Oyez, onClose: () -> Unit) {
    ModalBottomSheet(onClose, sheetState = rememberModalBottomSheetState(),
        containerColor = MaterialTheme.colorScheme.surfaceContainerLow) {
        Column(Modifier.verticalScroll(rememberScrollState()).padding(start = 20.dp, end = 20.dp, bottom = 24.dp)) {
            Text(oyez.name, style = CaseName)
            if (oyez.detail.isNotEmpty()) Faint(oyez.detail)
            if (oyez.votes.isNotEmpty()) Votes(oyez.votes)
            else if (oyez.authors.isNotEmpty()) Authors(oyez.authors)
            SelectionContainer {
                Column {
                    for ((heading, text) in oyez.summary) {
                        Heading(heading)
                        Text(text, style = Prose)
                    }
                }
            }
            Spacer(Modifier.size(12.dp))
            TextButton({ app.browse(oyez.url) }) {
                Text(if (oyez.argued) "Hear the oral argument on Oyez" else "See the case on Oyez")
            }
            Faint("Votes, pictures and summary from Oyez (oyez.org)")
        }
    }
}

/** Oyez's own words, set as the opinion is. */
private val Prose = TextStyle(fontFamily = FontFamily.Serif, fontSize = 16.sp, lineHeight = 24.sp)

@Composable
private fun Faint(text: String) = Text(text, style = MaterialTheme.typography.bodySmall,
    color = MaterialTheme.colorScheme.onSurfaceVariant)

@Composable
private fun Heading(text: String, color: Color = MaterialTheme.colorScheme.onSurfaceVariant) =
    Text(text, Modifier.padding(top = 20.dp, bottom = 6.dp).semantics { heading() }, color = color,
        style = MaterialTheme.typography.titleSmall)

/** The votes of a case, one at a time where it decided several questions. */
@Composable
private fun Votes(votes: List<Vote>) {
    var at by remember { mutableIntStateOf(0) }
    val vote = votes[at]
    if (votes.size > 1) {
        Heading("The Court voted on ${votes.size} issues")
        Row(Modifier.horizontalScroll(rememberScrollState()), Arrangement.spacedBy(8.dp)) {
            votes.forEachIndexed { i, each -> FilterChip(i == at, { at = i }, { Text("${i + 1}:  ${each.split}") }) }
        }
        if (vote.holding.isNotEmpty()) Text(vote.holding, Modifier.padding(top = 8.dp),
            style = Prose)
    }
    Row(Modifier.padding(top = 12.dp), Arrangement.spacedBy(12.dp), Alignment.CenterVertically) {
        Text(vote.split, style = MaterialTheme.typography.headlineMedium, fontFamily = FontFamily.Serif)
        Faint(listOf(vote.type, if (vote.winner.isEmpty()) "" else "in favor of ${vote.winner}")
            .filter { it.isNotEmpty() }.joinToString(", ").replaceFirstChar(Char::uppercase))
    }
    Side("Majority", "majority", vote.majority)
    Side("Dissent", "dissent", vote.dissent)
    Side("Did not participate", "", vote.other)
}

@Composable
private fun Side(heading: String, kind: String, justices: List<Justice>) {
    if (justices.isEmpty()) return
    // Fewer to a row where the phone's type is set large, for their names.
    val across = if (LocalDensity.current.fontScale > 1.15f) 4 else 5
    Heading("$heading · ${justices.size}", kindColor(kind))
    for (row in justices.chunked(across)) Row(Modifier.fillMaxWidth().padding(bottom = 8.dp)) {
        for (justice in row) Column(Modifier.weight(1f), horizontalAlignment = Alignment.CenterHorizontally) {
            Portrait(justice, kindColor(kind))
            Text(justice.last, Modifier.padding(top = 4.dp), style = MaterialTheme.typography.labelMedium,
                maxLines = 1, overflow = TextOverflow.Ellipsis)
            if (justice.wrote.isNotEmpty()) Text(
                // "Majority" under a Justice in the majority would say nothing.
                if (justice.wrote == "majority") "opinion" else justice.wrote,
                style = MaterialTheme.typography.labelSmall, color = kindColor(justice.wrote),
                textAlign = TextAlign.Center, maxLines = 1, softWrap = false)
        }
        if (row.size < across) Spacer(Modifier.weight((across - row.size).toFloat()))
    }
}

private val portraits = java.util.concurrent.ConcurrentHashMap<String, ImageBitmap>()

/** A Justice's picture, or the first letter of the name until there is one. */
@Composable
private fun Portrait(justice: Justice, ring: Color) {
    val picture by produceState(portraits[justice.portrait], justice.portrait) {
        value = portraits[justice.portrait]
        if (value != null || justice.portrait.isEmpty()) return@produceState
        val file = Engine.portrait(justice.portrait) ?: return@produceState
        value = withContext(Dispatchers.IO) { BitmapFactory.decodeFile(file.path)?.asImageBitmap() }
            ?.also { portraits[justice.portrait] = it }
    }
    Box(Modifier.size(56.dp).clip(CircleShape).background(ring.copy(alpha = .14f)).border(2.dp, ring, CircleShape),
        Alignment.Center) {
        val shown = picture
        if (shown != null) Image(shown, null, Modifier.fillMaxSize(), contentScale = ContentScale.Crop)
        else Text(justice.last.take(1), style = MaterialTheme.typography.titleLarge, fontFamily = FontFamily.Serif, color = ring)
    }
}

/** Who wrote, where Oyez has not recorded who joined them. */
@Composable
private fun Authors(authors: Map<String, List<String>>) {
    for ((kind, heading) in listOf("majority" to "Opinion of the Court", "concurrence" to "Concurring",
        "dissent" to "Dissenting")) {
        val names = authors[kind] ?: continue
        Heading(heading, kindColor(kind))
        Text(names.joinToString(), style = MaterialTheme.typography.bodyLarge)
    }
    Spacer(Modifier.size(8.dp))
    Faint("Oyez has not recorded how each Justice voted.")
}
