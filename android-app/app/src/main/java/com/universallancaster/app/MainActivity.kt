package com.universallancaster.app

import android.content.Context
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.launch

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContent {
            MaterialTheme(
                colorScheme = darkColorScheme(
                    primary = Color(0xFF7C4DFF),
                    background = Color(0xFF0F1117),
                    surface = Color(0xFF181B24),
                )
            ) {
                Surface(modifier = Modifier.fillMaxSize(), color = Color(0xFF0F1117)) {
                    CasterAppScreen()
                }
            }
        }
    }
}

@Composable
fun CasterAppScreen() {
    val ctx = LocalContext.current
    val prefs = remember { ctx.getSharedPreferences("lan_caster_prefs", Context.MODE_PRIVATE) }
    val api = remember { CasterApiClient() }
    val scope = rememberCoroutineScope()

    var serverUrl by remember { mutableStateOf(prefs.getString("server_url", "http://192.168.1.100:8088") ?: "") }
    var pin by remember { mutableStateOf(prefs.getString("pin", "") ?: "") }
    var deviceType by remember { mutableStateOf(prefs.getString("device_type", "roku") ?: "roku") }
    var targetIp by remember { mutableStateOf(prefs.getString("ip_$deviceType", "") ?: "") }
    var videoUrl by remember { mutableStateOf("") }
    var rokuText by remember { mutableStateOf("") }
    var status by remember { mutableStateOf("Enter your server URL & PIN, then scan or control your TV.") }

    fun savePrefs() {
        prefs.edit()
            .putString("server_url", serverUrl.trim())
            .putString("pin", pin.trim())
            .putString("device_type", deviceType)
            .putString("ip_$deviceType", targetIp.trim())
            .apply()
    }

    fun sendKey(key: String) {
        savePrefs()
        if (targetIp.isBlank()) {
            status = "Enter or scan a device IP first."
            return
        }
        scope.launch {
            runCatching { api.sendKeypress(serverUrl, deviceType, targetIp, key) }
                .onSuccess { status = "Sent $key to $deviceType ($targetIp)." }
                .onFailure { status = "Error: ${it.message}" }
        }
    }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Text(
            text = "Universal LAN Stream Caster",
            fontSize = 20.sp,
            fontWeight = FontWeight.Bold,
            color = Color(0xFFEEF1F7),
        )

        // Server connection card
        Card(colors = CardDefaults.cardColors(containerColor = Color(0xFF181B24))) {
            Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text("Server Connection", fontWeight = FontWeight.SemiBold, color = Color(0xFF9AA3B2))
                OutlinedTextField(
                    value = serverUrl,
                    onValueChange = { serverUrl = it },
                    label = { Text("Server URL (http or https)") },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth(),
                )
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                    OutlinedTextField(
                        value = pin,
                        onValueChange = { pin = it },
                        label = { Text("4-digit PIN") },
                        singleLine = true,
                        visualTransformation = PasswordVisualTransformation(),
                        modifier = Modifier.weight(1f),
                    )
                    Button(onClick = {
                        savePrefs()
                        scope.launch {
                            runCatching { api.authenticatePin(serverUrl, pin) }
                                .onSuccess { status = if (it) "Unlocked Phone Remote!" else "PIN rejected." }
                                .onFailure { status = "PIN error: ${it.message}" }
                        }
                    }) {
                        Text("Unlock")
                    }
                }
            }
        }

        // Device selector & IP
        Card(colors = CardDefaults.cardColors(containerColor = Color(0xFF181B24))) {
            Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                val devices = listOf("roku" to "Roku", "chromecast" to "Cast", "appletv" to "Apple TV", "firetv" to "Fire TV")
                Row(horizontalArrangement = Arrangement.spacedBy(6.dp), modifier = Modifier.fillMaxWidth()) {
                    devices.forEach { (id, label) ->
                        FilterChip(
                            selected = deviceType == id,
                            onClick = {
                                deviceType = id
                                targetIp = prefs.getString("ip_$id", "") ?: ""
                                savePrefs()
                            },
                            label = { Text(label, fontSize = 12.sp) },
                            modifier = Modifier.weight(1f),
                        )
                    }
                }
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                    OutlinedTextField(
                        value = targetIp,
                        onValueChange = { targetIp = it },
                        label = { Text("Target TV IP") },
                        singleLine = true,
                        modifier = Modifier.weight(1f),
                    )
                    Button(onClick = {
                        savePrefs()
                        scope.launch {
                            status = "Scanning LAN for $deviceType..."
                            runCatching { api.discoverDevices(serverUrl, deviceType) }
                                .onSuccess { list ->
                                    if (list.isNotEmpty()) {
                                        targetIp = list.first().ip
                                        savePrefs()
                                        status = "Found ${list.first().name} (${list.first().ip})"
                                    } else {
                                        status = "No $deviceType devices found."
                                    }
                                }
                                .onFailure { status = "Scan error: ${it.message}" }
                        }
                    }) {
                        Text("Scan")
                    }
                }
            }
        }

        // Quick Cast URL
        Card(colors = CardDefaults.cardColors(containerColor = Color(0xFF181B24))) {
            Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text("Cast Web URL / Live Stream", fontWeight = FontWeight.SemiBold, color = Color(0xFF9AA3B2))
                OutlinedTextField(
                    value = videoUrl,
                    onValueChange = { videoUrl = it },
                    label = { Text("https://...") },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth(),
                )
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Button(
                        modifier = Modifier.weight(1f),
                        onClick = {
                            savePrefs()
                            scope.launch {
                                status = "Casting..."
                                runCatching { api.castUrl(serverUrl, deviceType, targetIp, videoUrl) }
                                    .onSuccess { status = "Casting \"$it\"!" }
                                    .onFailure { status = "Cast error: ${it.message}" }
                            }
                        },
                    ) { Text("Cast to TV") }
                    OutlinedButton(onClick = {
                        scope.launch {
                            runCatching { api.stopStream(serverUrl) }
                                .onSuccess { status = "Stopped active stream." }
                                .onFailure { status = "Stop error: ${it.message}" }
                        }
                    }) { Text("Stop") }
                }
            }
        }

        // Native Physical-Style Remote
        Card(colors = CardDefaults.cardColors(containerColor = Color(0xFF181B24))) {
            Column(
                modifier = Modifier.fillMaxWidth().padding(16.dp),
                horizontalAlignment = Alignment.CenterHorizontally,
                verticalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                Text("${deviceType.uppercase()} Remote", fontWeight = FontWeight.Bold, color = Color(0xFFEEF1F7))

                // Power + Back + Home
                Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                    Button(onClick = { sendKey("Back") }, shape = RoundedCornerShape(18.dp)) { Text("Back") }
                    Button(
                        onClick = { sendKey("Power") },
                        shape = CircleShape,
                        colors = ButtonDefaults.buttonColors(containerColor = Color(0xFF4A2029)),
                    ) { Text("Pwr", color = Color(0xFFFF7A85)) }
                    Button(onClick = { sendKey("Home") }, shape = RoundedCornerShape(18.dp)) { Text("Home") }
                }

                // Purple Cross D-Pad
                val dpadColor = if (deviceType == "roku") Color(0xFF6C2DC7) else Color(0xFF2B3142)
                Button(onClick = { sendKey("Up") }, colors = ButtonDefaults.buttonColors(containerColor = dpadColor)) { Text("▲") }
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Button(onClick = { sendKey("Left") }, colors = ButtonDefaults.buttonColors(containerColor = dpadColor)) { Text("◀") }
                    Button(onClick = { sendKey("Select") }, colors = ButtonDefaults.buttonColors(containerColor = dpadColor)) { Text("OK") }
                    Button(onClick = { sendKey("Right") }, colors = ButtonDefaults.buttonColors(containerColor = dpadColor)) { Text("▶") }
                }
                Button(onClick = { sendKey("Down") }, colors = ButtonDefaults.buttonColors(containerColor = dpadColor)) { Text("▼") }

                // Transport + Volume
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    OutlinedButton(onClick = { sendKey("Rev") }) { Text("⏪") }
                    Button(onClick = { sendKey("Play") }) { Text("⏯") }
                    OutlinedButton(onClick = { sendKey("Fwd") }) { Text("⏩") }
                }
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    OutlinedButton(onClick = { sendKey("VolumeDown") }) { Text("Vol -") }
                    OutlinedButton(onClick = { sendKey("VolumeMute") }) { Text("Mute") }
                    OutlinedButton(onClick = { sendKey("VolumeUp") }) { Text("Vol +") }
                }

                if (deviceType == "roku") {
                    Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        listOf("netflix" to "Netflix", "youtube" to "YouTube", "disneyplus" to "Disney+", "tubi" to "Tubi").forEach { (id, label) ->
                            OutlinedButton(
                                onClick = {
                                    scope.launch {
                                        runCatching { api.launchRokuApp(serverUrl, targetIp, id) }
                                            .onSuccess { status = "Launched $it on Roku." }
                                            .onFailure { status = "Launch error: ${it.message}" }
                                    }
                                },
                                contentPadding = PaddingValues(horizontal = 8.dp, vertical = 4.dp),
                            ) { Text(label, fontSize = 11.sp) }
                        }
                    }
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                        OutlinedTextField(
                            value = rokuText,
                            onValueChange = { rokuText = it },
                            label = { Text("Type on Roku") },
                            singleLine = true,
                            modifier = Modifier.weight(1f),
                        )
                        Button(onClick = {
                            val txt = rokuText
                            if (txt.isNotBlank()) {
                                scope.launch {
                                    runCatching { api.sendRokuText(serverUrl, targetIp, txt) }
                                        .onSuccess {
                                            rokuText = ""
                                            status = "Typed \"$txt\" on Roku."
                                        }
                                        .onFailure { status = "Text error: ${it.message}" }
                                }
                            }
                        }) { Text("Send") }
                    }
                }
            }
        }

        // Status readout
        Box(
            modifier = Modifier
                .fillMaxWidth()
                .background(Color(0xFF12151E), RoundedCornerShape(10.dp))
                .padding(12.dp)
        ) {
            Text(status, color = Color(0xFFB7D0FF), fontSize = 13.sp)
        }
    }
}
