package com.universallancaster.app

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.io.BufferedReader
import java.io.InputStreamReader
import java.net.CookieHandler
import java.net.CookieManager
import java.net.CookiePolicy
import java.net.HttpURLConnection
import java.net.InetAddress
import java.net.URL
import java.security.SecureRandom
import java.security.cert.X509Certificate
import javax.net.ssl.HttpsURLConnection
import javax.net.ssl.SSLContext
import javax.net.ssl.TrustManager
import javax.net.ssl.X509TrustManager

data class DiscoveredDevice(
    val ip: String,
    val name: String,
    val type: String,
)

class CasterApiClient(
    private val allowSelfSignedLanTls: Boolean = true,
) {
    init {
        if (CookieHandler.getDefault() == null) {
            CookieHandler.setDefault(CookieManager(null, CookiePolicy.ACCEPT_ALL))
        }
    }

    private fun isPrivateLanHost(host: String): Boolean {
        return try {
            val addr = InetAddress.getByName(host)
            addr.isSiteLocalAddress || addr.isLoopbackAddress || addr.isLinkLocalAddress
        } catch (_: Exception) {
            false
        }
    }

    private fun configureLanTls(conn: HttpsURLConnection, host: String) {
        if (!allowSelfSignedLanTls || !isPrivateLanHost(host)) return
        val trustLan = arrayOf<TrustManager>(
            object : X509TrustManager {
                override fun checkClientTrusted(chain: Array<X509Certificate>, authType: String) {}
                override fun checkServerTrusted(chain: Array<X509Certificate>, authType: String) {}
                override fun getAcceptedIssuers(): Array<X509Certificate> = emptyArray()
            }
        )
        val sc = SSLContext.getInstance("TLS")
        sc.init(null, trustLan, SecureRandom())
        conn.sslSocketFactory = sc.socketFactory
        conn.setHostnameVerifier { hostname, _ -> isPrivateLanHost(hostname) }
    }

    private suspend fun requestJson(
        serverBase: String,
        method: String,
        path: String,
        body: JSONObject? = null,
    ): JSONObject = withContext(Dispatchers.IO) {
        val base = serverBase.trim().trimEnd('/')
        val url = URL("$base$path")
        val conn = (url.openConnection() as HttpURLConnection).apply {
            requestMethod = method
            connectTimeout = 6000
            readTimeout = 15000
            setRequestProperty("Accept", "application/json")
            if (method == "POST") {
                setRequestProperty("Content-Type", "application/json")
                doOutput = true
            }
        }
        if (conn is HttpsURLConnection) {
            configureLanTls(conn, url.host)
        }
        try {
            if (method == "POST") {
                val payload = (body ?: JSONObject()).toString().toByteArray(Charsets.UTF_8)
                conn.outputStream.use { it.write(payload) }
            }
            val code = conn.responseCode
            val stream = if (code in 200..299) conn.inputStream else (conn.errorStream ?: conn.inputStream)
            val text = BufferedReader(InputStreamReader(stream, Charsets.UTF_8)).use { it.readText() }
            val json = if (text.isNotBlank()) JSONObject(text) else JSONObject()
            if (code !in 200..299) {
                val msg = json.optString("error", "HTTP $code")
                throw IllegalStateException(msg)
            }
            json
        } finally {
            conn.disconnect()
        }
    }

    suspend fun authenticatePin(serverBase: String, pin: String): Boolean {
        val res = requestJson(
            serverBase,
            "POST",
            "/api/auth/pin",
            JSONObject().put("pin", pin.trim()),
        )
        return res.optBoolean("ok", false)
    }

    suspend fun discoverDevices(serverBase: String, deviceType: String): List<DiscoveredDevice> {
        val res = requestJson(serverBase, "GET", "/api/discover?device=$deviceType")
        val arr = res.optJSONArray("devices") ?: return emptyList()
        val list = mutableListOf<DiscoveredDevice>()
        for (i in 0 until arr.length()) {
            val obj = arr.getJSONObject(i)
            list.add(
                DiscoveredDevice(
                    ip = obj.optString("ip"),
                    name = obj.optString("name", obj.optString("ip")),
                    type = deviceType,
                )
            )
        }
        return list
    }

    suspend fun castUrl(serverBase: String, deviceType: String, targetIp: String, url: String): String {
        val res = requestJson(
            serverBase,
            "POST",
            "/api/cast",
            JSONObject()
                .put("url", url.trim())
                .put("device_type", deviceType)
                .put("target_ip", targetIp.trim())
                .put("roku_ip", targetIp.trim())
                .put("extractor_mode", "auto")
                .put("native_app", deviceType == "roku"),
        )
        return res.optString("title", url)
    }

    suspend fun sendKeypress(serverBase: String, deviceType: String, targetIp: String, key: String) {
        requestJson(
            serverBase,
            "POST",
            "/api/keypress",
            JSONObject()
                .put("device_type", deviceType)
                .put("target_ip", targetIp.trim())
                .put("roku_ip", targetIp.trim())
                .put("key", key),
        )
    }

    suspend fun launchRokuApp(serverBase: String, targetIp: String, appKey: String): String {
        val res = requestJson(
            serverBase,
            "POST",
            "/api/roku/launch",
            JSONObject()
                .put("target_ip", targetIp.trim())
                .put("roku_ip", targetIp.trim())
                .put("app", appKey),
        )
        return res.optString("app", appKey)
    }

    suspend fun sendRokuText(serverBase: String, targetIp: String, text: String) {
        requestJson(
            serverBase,
            "POST",
            "/api/roku/text",
            JSONObject()
                .put("target_ip", targetIp.trim())
                .put("roku_ip", targetIp.trim())
                .put("text", text),
        )
    }

    suspend fun stopStream(serverBase: String) {
        requestJson(serverBase, "POST", "/api/stream/stop", JSONObject())
    }
}
