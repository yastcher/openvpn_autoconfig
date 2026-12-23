package net.relayvpn.app

import java.net.URI
import java.net.URISyntaxException
import java.net.URLDecoder
import java.util.UUID

/** Accept only supported links, never raw core JSON or subscriptions. */
internal class Profile private constructor(
    private val id: String,
    val host: String,
    val port: Int,
    val sni: String,
    val transport: String,
    val path: String?,
) {
    companion object {
        const val MAX_LENGTH = 4096
        const val MTU = 1500
        private const val LABEL = "[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
        private val namePattern = Regex("$LABEL(?:\\.$LABEL)*")
        private val ipv6Pattern = Regex("[a-fA-F0-9:.]+")
        private val pathPattern = Regex("/[a-zA-Z0-9_./~-]{0,255}")

        private fun invalid(): Nothing = throw IllegalArgumentException("Неподдерживаемая ссылка профиля")
        private fun validName(host: String) = host.length <= 253 && namePattern.matches(host)

        fun parse(text: String?): Profile {
            if (text == null || text.length > MAX_LENGTH || text.toByteArray(Charsets.UTF_8).size > MAX_LENGTH) invalid()
            try {
                val uri = URI(text.trim { it <= ' ' })
                if (uri.scheme != "vless" || uri.rawPath != "") invalid()
                val id = uri.rawUserInfo ?: invalid()
                if (!UUID.fromString(id).toString().equals(id, ignoreCase = true)) invalid()
                val literal = uri.host ?: invalid()
                // URI validated the IPv6 literal. Disallow zone IDs or encoded characters.
                val host = if (literal.startsWith('[')) {
                    literal.removeSurrounding("[", "]").also { if (!ipv6Pattern.matches(it)) invalid() }
                } else {
                    literal.also { if (!validName(it)) invalid() }
                }
                val port = if (uri.port == -1) 8443 else uri.port
                if (port !in 1..65535) invalid()

                val query = mutableMapOf<String, String>()
                val rawQuery = uri.rawQuery ?: invalid()
                for (pair in rawQuery.split('&')) {
                    val item = pair.split('=', limit = 2)
                    if (item.size != 2 || item[0] in query) invalid()
                    query[item[0]] = URLDecoder.decode(item[1], "UTF-8")
                }
                if (query.remove("security") != "tls") invalid()
                val encryption = query.remove("encryption")
                if (encryption != null && encryption != "none") invalid()
                val transport = when (query.remove("type")) {
                    null, "raw", "tcp" -> "tcp"
                    "xhttp" -> "xhttp"
                    else -> invalid()
                }
                val sni = query.remove("sni") ?: host
                if (!validName(sni) && !(sni == host && ':' in host)) invalid()
                val path = if (transport == "xhttp") {
                    val value = query.remove("path") ?: "/"
                    val mode = query.remove("mode")
                    if (!pathPattern.matches(value) || (mode != null && mode != "auto")) invalid()
                    value
                } else null
                // Includes allowInsecure and unsupported routing/transport overrides.
                if (query.isNotEmpty()) invalid()
                return Profile(id, host, port, sni, transport, path)
            } catch (_: URISyntaxException) {
                invalid()
            } catch (_: IllegalArgumentException) {
                // Parser exceptions can include the entire credential. Do not retain the cause.
                invalid()
            }
        }
    }

    fun coreConfig(): String {
        // Only allow-listed fields are interpolated; none can contain JSON quotes or escapes.
        val xhttp = path?.let { ""","xhttpSettings":{"mode":"auto","path":"$it"}""" }.orEmpty()
        return """{"log":{"loglevel":"none"},"inbounds":[{"protocol":"tun","settings":{"name":"relay","MTU":$MTU}}],""" +
            """"outbounds":[{"protocol":"vless","settings":{"address":"$host","port":$port,"id":"$id","encryption":"none"},""" +
            """"streamSettings":{"network":"$transport","security":"tls","tlsSettings":{"useSystemCA":true,"minVersion":"1.3","serverName":"$sni"}$xhttp}}]}"""
    }
}
