@file:OptIn(ExperimentalMaterial3Api::class)

package com.getcases.android

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SegmentedButton
import androidx.compose.material3.SegmentedButtonDefaults
import androidx.compose.material3.SingleChoiceSegmentedButtonRow
import androidx.compose.material3.Slider
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

@Composable
private fun Part(title: String, content: @Composable () -> Unit) {
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Text(title, style = MaterialTheme.typography.titleMedium)
        content()
    }
}

@Composable
private fun <T> Choice(options: List<Pair<T, String>>, chosen: T, choose: (T) -> Unit) {
    SingleChoiceSegmentedButtonRow(Modifier.fillMaxWidth()) {
        options.forEachIndexed { i, (value, label) ->
            SegmentedButton(chosen == value, { choose(value) }, SegmentedButtonDefaults.itemShape(i, options.size)) {
                Text(label)
            }
        }
    }
}

@Composable
fun SettingsScreen(app: AppState) {
    val choices = app.choices
    val faint = MaterialTheme.colorScheme.onSurfaceVariant
    Scaffold(topBar = { ReadBar(app, "Settings", "") }, snackbarHost = { SnackbarHost(app.messages) }) { padding ->
        Column(
            Modifier.padding(padding).imePadding().fillMaxSize().verticalScroll(rememberScrollState()).padding(20.dp),
            Arrangement.spacedBy(28.dp),
        ) {
            Part("Open a case as") {
                Choice(listOf(false to "Text", true to "PDF"), choices.scanFirst, choices::openScanFirst)
            }
            Part("Text size") {
                Slider(choices.textSize.toFloat(), { choices.useTextSize(it.toInt()); app.look() },
                    valueRange = 13f..27f, steps = 13)
                Text("The judicial Power of the United States", style = CaseName, fontSize = choices.textSize.sp)
            }
            Part("Appearance") {
                Choice(listOf("" to "Phone’s", "light" to "Light", "dark" to "Dark"), choices.theme, choices::useTheme)
            }
            Part("Cite state cases by") {
                Choice(listOf(false to "Reporter", true to "State’s number"), app.stateNumbers) {
                    app.stateNumbers = it
                    app.launch { Engine.citeByStateNumbers(it) }
                }
                Text(if (app.stateNumbers) "2016 UT 20, 372 P.3d 629: as the states’ own courts want it."
                    else "372 P.3d 629 (Utah 2016): as most federal courts do.", color = faint)
            }
            Part("CourtListener") { Token(app) }
            Part("Saved copies") {
                Text("The last cases and statutes read are kept on the phone, to open at once and without a " +
                    "connection.", color = faint)
                OutlinedButton({ app.launch { Engine.clearKept(); app.say("Saved copies deleted") } }) {
                    Text("Delete saved copies")
                }
            }
            Text("GetCases ${BuildConfig.VERSION_NAME}. Texts are from Google Scholar, static.case.law and " +
                "CourtListener; scans from the Library of Congress, GovInfo, static.case.law and the Supreme " +
                "Court; statutes from the Office of the Law Revision Counsel, eCFR and Cornell LII. Check " +
                "what you cite against the official source.",
                color = faint, style = MaterialTheme.typography.bodySmall)
        }
    }
}

@Composable
private fun Token(app: AppState) {
    val faint = MaterialTheme.colorScheme.onSurfaceVariant
    var typed by remember { mutableStateOf("") }
    var wrong by remember { mutableStateOf("") }
    var asking by remember { mutableStateOf(false) }
    if (app.hasToken) {
        Text("A token is saved: searches and texts use CourtListener too.", color = faint)
        OutlinedButton({ app.launch { Engine.setToken(""); app.hasToken = false } }) { Text("Remove the token") }
        return
    }
    Text("With a free API token, cases are searched for on CourtListener too, and its text is read where " +
        "Google Scholar cannot be.", color = faint)
    OutlinedTextField(typed, { typed = it.trim(); wrong = "" }, Modifier.fillMaxWidth(), label = { Text("API token") },
        singleLine = true, visualTransformation = PasswordVisualTransformation(),
        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password), isError = wrong.isNotEmpty(),
        supportingText = if (wrong.isEmpty()) null else ({ Text(wrong) }))
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
        Button({
            asking = true
            app.launch {
                wrong = Engine.setToken(typed)
                asking = false
                if (wrong.isEmpty()) { app.hasToken = true; typed = ""; app.say("Token saved") }
            }
        }, enabled = typed.isNotEmpty() && !asking) { Text(if (asking) "Checking…" else "Save") }
        TextButton({ app.browse("https://www.courtlistener.com/help/api/rest/#permissions") }) { Text("Get a token") }
    }
}
