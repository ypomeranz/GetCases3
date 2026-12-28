package com.getcases.android

import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Typography
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.luminance
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.sp

// The readers' paper and ink are the same colors (assets/web/reader.css).
private val Light = lightColorScheme(
    primary = Color(0xFF1F4E8C), onPrimary = Color.White,
    primaryContainer = Color(0xFFD9E5F6), onPrimaryContainer = Color(0xFF12305A),
    secondary = Color(0xFF6B665D), onSecondary = Color.White,
    secondaryContainer = Color(0xFFE3ECF8), onSecondaryContainer = Color(0xFF17324F),
    background = Color(0xFFFFFDF8), onBackground = Color(0xFF1D1B18),
    surface = Color(0xFFFFFDF8), onSurface = Color(0xFF1D1B18),
    surfaceVariant = Color(0xFFF1ECE1), onSurfaceVariant = Color(0xFF6B665D),
    surfaceContainerLowest = Color.White, surfaceContainerLow = Color(0xFFFAF6EC),
    surfaceContainer = Color(0xFFF6F1E6), surfaceContainerHigh = Color(0xFFF1ECE1),
    surfaceContainerHighest = Color(0xFFEBE5D8),
    outline = Color(0xFFA39C8D), outlineVariant = Color(0xFFDDD6C8),
)
private val Dark = darkColorScheme(
    primary = Color(0xFF9DC1F5), onPrimary = Color(0xFF0E2A4D),
    primaryContainer = Color(0xFF26456F), onPrimaryContainer = Color(0xFFD9E5F6),
    secondary = Color(0xFFB5B0A5), onSecondary = Color(0xFF25231F),
    secondaryContainer = Color(0xFF2B3A50), onSecondaryContainer = Color(0xFFD9E5F6),
    background = Color(0xFF14161A), onBackground = Color(0xFFE4E1DA),
    surface = Color(0xFF14161A), onSurface = Color(0xFFE4E1DA),
    surfaceVariant = Color(0xFF2A2D33), onSurfaceVariant = Color(0xFFA5A198),
    surfaceContainerLowest = Color(0xFF0F1114), surfaceContainerLow = Color(0xFF191C21),
    surfaceContainer = Color(0xFF1D2026), surfaceContainerHigh = Color(0xFF252930),
    surfaceContainerHighest = Color(0xFF2E323A),
    outline = Color(0xFF7D7A73), outlineVariant = Color(0xFF34373D),
)

/** How the name of a case is set. */
val CaseName = TextStyle(fontFamily = FontFamily.Serif, fontWeight = FontWeight.Medium,
    fontSize = 17.sp, lineHeight = 23.sp)

/** The color of a writing of *kind*, as reader.css has its heading. */
@Composable
fun kindColor(kind: String): Color {
    val dark = MaterialTheme.colorScheme.surface.luminance() < .5f
    return when (kind) {
        "majority", "plurality" -> MaterialTheme.colorScheme.primary
        "concurrence" -> if (dark) Color(0xFF8FD0A8) else Color(0xFF2F7D4F)
        "dissent" -> if (dark) Color(0xFFEC9A86) else Color(0xFFB3452E)
        else -> MaterialTheme.colorScheme.onSurfaceVariant
    }
}

@Composable
fun GetCasesTheme(dark: Boolean, content: @Composable () -> Unit) {
    MaterialTheme(colorScheme = if (dark) Dark else Light, typography = Typography(), content = content)
}
