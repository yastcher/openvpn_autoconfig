#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$0")"
out=$(mktemp -d)
trap 'rm -rf -- "$out"' EXIT
./kotlin-toolchain.sh "$out"
stdlib="$out/kotlinc/lib/kotlin-stdlib.jar"
"$out/kotlinc/bin/kotlinc" -jvm-target 11 -no-stdlib -no-reflect -classpath "$stdlib" \
    src/net/relayvpn/app/Profile.kt test/ProfileTest.kt -d "$out/tests.jar"
java -cp "$out/tests.jar:$stdlib" net.relayvpn.app.ProfileTestKt | python3 -c '
import json, sys
xhttp, tcp = (json.loads(line) for line in sys.stdin)
for config in (xhttp, tcp):
    [inbound] = config["inbounds"]
    assert inbound == {"protocol": "tun", "settings": {"name": "relay", "MTU": 1500}}
    [outbound] = config["outbounds"]
    assert outbound["protocol"] == "vless"
    assert outbound["settings"] == {"address": "192.0.2.1", "port": 8443, "id": "00000000-0000-4000-8000-000000000001", "encryption": "none"}
    stream = outbound["streamSettings"]
    is_xhttp = config is xhttp
    assert stream["security"] == "tls"
    assert stream["tlsSettings"] == {"useSystemCA": True, "minVersion": "1.3", "serverName": "vpn.example.org" if is_xhttp else "192.0.2.1"}
    assert stream["network"] == ("xhttp" if is_xhttp else "tcp")
    assert stream.get("xhttpSettings") == ({"mode": "auto", "path": "/connect"} if is_xhttp else None)
    assert config["log"]["loglevel"] == "none"
print("Kotlin profile parsing, TLS validation, redaction and both tunnel configs: OK")
'
