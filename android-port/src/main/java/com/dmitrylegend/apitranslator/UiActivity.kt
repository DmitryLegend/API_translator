package com.dmitrylegend.apitranslator

import android.content.Context
import android.content.Intent
import android.os.Build
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Menu
import androidx.compose.material.icons.filled.Movie
import androidx.compose.material.icons.filled.Palette
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.dynamicDarkColorScheme
import androidx.compose.material3.dynamicLightColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.toArgb
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.unit.dp

enum class RootTab { MENU, DEEPL, OVERLAY, THEME }

class UiActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        setContent { AppRoot() }
    }
}

@Composable
fun AppRoot() {
    val context = LocalContext.current
    val prefs = remember { context.getSharedPreferences("podstrochnik", Context.MODE_PRIVATE) }

    var tab by remember { mutableStateOf(RootTab.MENU) }
    var accentArgb by remember { mutableStateOf(prefs.getInt("accent", 0xFF6750A4.toInt())) }
    var dark by remember { mutableStateOf(prefs.getBoolean("dark", false)) }
    var dynamic by remember { mutableStateOf(prefs.getBoolean("dynamic", false)) }
    var overlayEnabled by remember { mutableStateOf(prefs.getBoolean("overlay", true)) }
    var deepLKey by remember { mutableStateOf(prefs.getString("deepl_key", "") ?: "") }
    var errorText by remember { mutableStateOf("") }

    val accent = Color(accentArgb)
    val useDynamic = dynamic && Build.VERSION.SDK_INT >= Build.VERSION_CODES.S
    val colorScheme = remember(accentArgb, dark, dynamic) {
        if (useDynamic) {
            if (dark) dynamicDarkColorScheme(context) else dynamicLightColorScheme(context)
        } else if (dark) {
            darkColorScheme(
                primary = accent,
                secondary = Color(0xFF03DAC6),
                tertiary = Color(0xFFFFB74D),
                background = Color(0xFF1A1C1E),
                surface = Color(0xFF1A1C1E),
                surfaceVariant = Color(0xFF49454F)
            )
        } else {
            lightColorScheme(
                primary = accent,
                secondary = Color(0xFF0061A4),
                tertiary = Color(0xFF006D32),
                background = Color(0xFFFBF8EF),
                surface = Color(0xFFFBF8EF),
                surfaceVariant = Color(0xFFE7E0EC)
            )
        }
    }

    MaterialTheme(colorScheme = colorScheme) {
        Scaffold(
            containerColor = colorScheme.background,
            bottomBar = { GlassBottomBar(selected = tab, onSelect = { tab = it }) }
        ) { innerPadding ->
            Box(modifier = Modifier.fillMaxSize().padding(innerPadding)) {
                when (tab) {
                    RootTab.MENU -> MainScreen(
                        errorText = errorText,
                        onNavigate = { tab = it },
                        onStartTranslation = {
                            try {
                                val pythonActivity = Class.forName("com.dmitrylegend.apitranslator.MainActivity")
                                context.startActivity(Intent(context, pythonActivity))
                            } catch (e: ClassNotFoundException) {
                                errorText = "Не удалось открыть экран перевода"
                            }
                        }
                    )
                    RootTab.DEEPL -> DeepLScreen(
                        key = deepLKey,
                        onKeyChange = { deepLKey = it },
                        onSave = { prefs.edit().putString("deepl_key", deepLKey).apply() }
                    )
                    RootTab.OVERLAY -> OverlayScreen(
                        enabled = overlayEnabled,
                        onEnabledChange = {
                            overlayEnabled = it
                            prefs.edit().putBoolean("overlay", it).apply()
                        }
                    )
                    RootTab.THEME -> ThemeScreen(
                        accent = accent,
                        onAccentChange = {
                            accentArgb = it
                            dynamic = false
                            prefs.edit()
                                .putInt("accent", it)
                                .putBoolean("dynamic", false)
                                .apply()
                        },
                        dark = dark,
                        onDarkChange = {
                            dark = it
                            prefs.edit().putBoolean("dark", it).apply()
                        },
                        dynamic = dynamic,
                        onDynamicChange = {
                            dynamic = it
                            prefs.edit().putBoolean("dynamic", it).apply()
                        }
                    )
                }
            }
        }
    }
}

@Composable
fun GlassBottomBar(selected: RootTab, onSelect: (RootTab) -> Unit) {
    NavigationBar(
        containerColor = Color(0xFF000000).copy(alpha = 0.65f),
        contentColor = Color.White
    ) {
        NavigationBarItem(
            selected = selected == RootTab.MENU,
            onClick = { onSelect(RootTab.MENU) },
            icon = { Icon(Icons.Filled.Menu, contentDescription = "Главное меню") },
            label = { Text("Меню") }
        )
        NavigationBarItem(
            selected = selected == RootTab.DEEPL,
            onClick = { onSelect(RootTab.DEEPL) },
            icon = { Icon(Icons.Filled.Settings, contentDescription = "DeepL") },
            label = { Text("DeepL") }
        )
        NavigationBarItem(
            selected = selected == RootTab.OVERLAY,
            onClick = { onSelect(RootTab.OVERLAY) },
            icon = { Icon(Icons.Filled.Movie, contentDescription = "Оверлей") },
            label = { Text("Оверлей") }
        )
        NavigationBarItem(
            selected = selected == RootTab.THEME,
            onClick = { onSelect(RootTab.THEME) },
            icon = { Icon(Icons.Filled.Palette, contentDescription = "Тема") },
            label = { Text("Тема") }
        )
    }
}

@Composable
fun ScreenColumn(content: @Composable () -> Unit) {
    Column(
        modifier = Modifier
            .fillMaxSize()
            .imePadding()
            .padding(20.dp)
            .verticalScroll(rememberScrollState()),
        verticalArrangement = Arrangement.spacedBy(16.dp),
        content = { content() }
    )
}

@Composable
fun CardSurface(content: @Composable () -> Unit) {
    Card(
        modifier = Modifier.fillMaxWidth(),
        shape = RoundedCornerShape(18.dp),
        colors = CardDefaults.cardColors(
            containerColor = MaterialTheme.colorScheme.surfaceVariant.copy(alpha = 0.55f)
        )
    ) {
        Column(
            modifier = Modifier.fillMaxWidth().padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp)
        ) {
            content()
        }
    }
}

@Composable
fun MainScreen(errorText: String, onNavigate: (RootTab) -> Unit, onStartTranslation: () -> Unit) {
    ScreenColumn {
        Spacer(Modifier.height(4.dp))
        Row(
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(16.dp)
        ) {
            Box(
                modifier = Modifier
                    .size(64.dp)
                    .background(MaterialTheme.colorScheme.primary, RoundedCornerShape(18.dp)),
                contentAlignment = Alignment.Center
            ) {
                Image(
                    painter = painterResource(R.drawable.ic_logo),
                    contentDescription = null,
                    modifier = Modifier.size(64.dp)
                )
            }
            Column {
                Text("Подстрочник", style = MaterialTheme.typography.headlineMedium)
                Text(
                    "Перевод того, что сейчас на экране",
                    style = MaterialTheme.typography.bodyMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant
                )
            }
        }
        Button(
            onClick = onStartTranslation,
            modifier = Modifier.fillMaxWidth().height(52.dp)
        ) {
            Text("Запустить перевод")
        }
        if (errorText.isNotEmpty()) {
            Text(errorText, color = MaterialTheme.colorScheme.error)
        }
        CardSurface {
            OutlinedButton(onClick = { onNavigate(RootTab.DEEPL) }, modifier = Modifier.fillMaxWidth()) {
                Text("Настройки DeepL")
            }
            OutlinedButton(onClick = { onNavigate(RootTab.OVERLAY) }, modifier = Modifier.fillMaxWidth()) {
                Text("Настройки оверлея")
            }
            OutlinedButton(onClick = { onNavigate(RootTab.THEME) }, modifier = Modifier.fillMaxWidth()) {
                Text("Тема и Material You")
            }
        }
    }
}

@Composable
fun DeepLScreen(key: String, onKeyChange: (String) -> Unit, onSave: () -> Unit) {
    var visible by remember { mutableStateOf(false) }
    var saved by remember { mutableStateOf(false) }
    ScreenColumn {
        Text("DeepL", style = MaterialTheme.typography.headlineMedium)
        CardSurface {
            OutlinedTextField(
                value = key,
                onValueChange = {
                    onKeyChange(it)
                    saved = false
                },
                label = { Text("API-ключ DeepL") },
                supportingText = { Text("Пусто — используется ключ из сборки") },
                visualTransformation = if (visible) VisualTransformation.None else PasswordVisualTransformation(),
                trailingIcon = {
                    TextButton(onClick = { visible = !visible }) {
                        Text(if (visible) "Скрыть" else "Показать")
                    }
                },
                modifier = Modifier.fillMaxWidth(),
                singleLine = true
            )
            Button(
                onClick = {
                    onSave()
                    saved = true
                },
                modifier = Modifier.fillMaxWidth()
            ) {
                Text("Сохранить")
            }
            if (saved) {
                Text("Ключ сохранён", color = MaterialTheme.colorScheme.primary)
            }
        }
    }
}

@Composable
fun OverlayScreen(enabled: Boolean, onEnabledChange: (Boolean) -> Unit) {
    ScreenColumn {
        Text("Оверлей", style = MaterialTheme.typography.headlineMedium)
        CardSurface {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text("Показывать перевод", style = MaterialTheme.typography.titleMedium)
                    Text(
                        "Полупрозрачная плашка с белым текстом поверх оригинала",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant
                    )
                }
                Switch(checked = enabled, onCheckedChange = onEnabledChange)
            }
        }
    }
}

@Composable
fun ThemeScreen(
    accent: Color,
    onAccentChange: (Int) -> Unit,
    dark: Boolean,
    onDarkChange: (Boolean) -> Unit,
    dynamic: Boolean,
    onDynamicChange: (Boolean) -> Unit
) {
    val swatches = listOf(
        Color(0xFF6750A4) to "Фиолетовый",
        Color(0xFF0061A4) to "Синий",
        Color(0xFF006D32) to "Зелёный",
        Color(0xFFC2185B) to "Розовый",
        Color(0xFF8A4B00) to "Оранжевый"
    )
    ScreenColumn {
        Text("Тема", style = MaterialTheme.typography.headlineMedium)
        CardSurface {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text("Тёмная тема", style = MaterialTheme.typography.titleMedium)
                    Text(
                        "Тёмный фон и светлый текст",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant
                    )
                }
                Switch(checked = dark, onCheckedChange = onDarkChange)
            }
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text("Цвета системы", style = MaterialTheme.typography.titleMedium)
                        Text(
                            "Material You подстраивается под обои",
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant
                        )
                    }
                    Switch(checked = dynamic, onCheckedChange = onDynamicChange)
                }
            }
        }
        Text("Акцентный цвет", style = MaterialTheme.typography.titleMedium)
        swatches.forEach { (color, name) ->
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .clickable { onAccentChange(color.toArgb()) }
                    .padding(vertical = 10.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(12.dp)
            ) {
                Box(
                    modifier = Modifier
                        .size(40.dp)
                        .background(color, CircleShape)
                        .then(
                            if (!dynamic && color == accent) {
                                Modifier.border(2.dp, MaterialTheme.colorScheme.onBackground, CircleShape)
                            } else {
                                Modifier
                            }
                        )
                )
                Text(name)
            }
        }
    }
}
