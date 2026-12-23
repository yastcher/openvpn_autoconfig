package net.relayvpn.app

// RFC 5737 and a non-secret synthetic UUID; no network is used.
private const val ID = "00000000-0000-4000-8000-000000000001"
private const val BASE = "vless://$ID@192.0.2.1:8443"
private const val QUERY = "?security=tls&encryption=none&sni=vpn.example.org&type=xhttp&mode=auto&path=%2Fconnect"

private fun reject(text: String?) {
    try {
        Profile.parse(text)
        error("Invalid profile accepted")
    } catch (expected: IllegalArgumentException) {
        check(ID !in expected.toString() && expected.cause == null) // Never echo the key.
    }
}

fun main() {
    val profile = Profile.parse(BASE + QUERY + "#My%20phone")
    check(profile.host == "192.0.2.1" && profile.port == 8443)
    check(profile.transport == "xhttp" && profile.path == "/connect" && profile.sni == "vpn.example.org")
    check(ID !in profile.toString())
    val tcp = Profile.parse("$BASE?security=tls&type=tcp")
    check(tcp.transport == "tcp" && tcp.path == null)
    check(Profile.parse("$BASE?security=tls&type=raw").coreConfig() == tcp.coreConfig())
    check(Profile.parse("$BASE?security=tls").coreConfig() == tcp.coreConfig())
    check(Profile.parse(BASE.replace("192.0.2.1:8443", "[2001:db8::7]") + QUERY).port == 8443)
    check(Profile.parse(" \t$BASE$QUERY\r\n").coreConfig() == profile.coreConfig())
    check(Profile.parse(BASE + QUERY + "#" + "a".repeat(Profile.MAX_LENGTH - BASE.length - QUERY.length - 1)).host == profile.host)

    reject(null)
    reject(BASE)
    reject(BASE + QUERY.replace("=tls", "=none"))
    reject("$BASE$QUERY&allowInsecure=1")
    reject("$BASE$QUERY&security=tls")
    reject("$BASE$QUERY&")
    reject(BASE + QUERY.replace("xhttp", "future"))
    reject(BASE + QUERY.replace("auto", "what"))
    reject("$BASE$QUERY&host=some-other-host.example")
    reject(BASE + QUERY.replace("2Fconnect", "0d%0aX"))
    reject(BASE + QUERY.replace("2Fconnect", "2F%22"))
    reject(BASE.replace(":8443", ":99999") + QUERY)
    reject(BASE.replace(":8443", ":0") + QUERY)
    reject(BASE.replace(ID, "foo") + QUERY)
    reject("https://vpn.example.org/subscription")
    reject("x".repeat(5000))
    reject(BASE + QUERY + "#" + "я".repeat(2200))
    println(profile.coreConfig())
    println(tcp.coreConfig())
}
