# Android client

Kotlin, Android API 24+. Import a VLESS profile and grant Android VPN permission.

Build with JDK 17+, Android SDK Platform 35 and Build Tools 35.0.0:

```sh
./test.sh
./build.sh
adb install -r build/relay-vpn-debug.apk
```

Use Android's Always-on VPN and Block connections without VPN for fail-closed routing. Keep profiles and signing keys private.

[Third-party notices](notices/)
