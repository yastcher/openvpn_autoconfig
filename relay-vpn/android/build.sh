#!/usr/bin/env bash
# Build with standard Android SDK tools. No Gradle plugins or bundled VPN binaries in Git.
set -euo pipefail
cd -- "$(dirname -- "$0")"
repo=$PWD
sdk=${ANDROID_HOME:-${ANDROID_SDK_ROOT:?Set ANDROID_HOME to your Android SDK}}
tools="$sdk/build-tools/35.0.0"
platform="$sdk/platforms/android-35/android.jar"
min_sdk=24
core_tag=v26.12.11
core_hash=228e169a49c44a7f49474c8eff900201c035f2e1abe16088dfeeaee491544d20
out="$repo/build"
mkdir -p "$out"
work=$(mktemp -d "$out/work.XXXXXX")
trap 'rm -rf -- "$work"' EXIT
aar="$out/libv2ray-$core_tag.aar"
if [[ ! -f "$aar" ]]; then
    curl --fail --silent --show-error --location --proto '=https' \
        "https://github.com/2dust/AndroidLibXrayLite/releases/download/$core_tag/libv2ray.aar" -o "$work/core.aar"
    echo "$core_hash  $work/core.aar" | sha256sum -c -
    mv -- "$work/core.aar" "$aar"
fi
echo "$core_hash  $aar" | sha256sum -c -
mkdir -p "$work/dex" "$work/aar" "$work/notices/notices"
unzip -q "$aar" 'classes.jar' 'jni/*' -d "$work/aar"
# geosite/geoip are unused: this app has no geographical split or domain-filter rules.
cp -R notices/. "$work/notices/notices/"
./kotlin-toolchain.sh "$work"
stdlib="$work/kotlinc/lib/kotlin-stdlib.jar"
# Only stdlib ships with the app. Keep its original notices and applicable third-party licenses.
licenses="$work/kotlinc/license"
kotlin_notices="$work/notices/notices/kotlin"
mkdir -p "$kotlin_notices"
cp "$licenses"/{COPYRIGHT,NOTICE,LICENSE}.txt "$licenses/third_party"/{gwt_license,guava_license,boost_LICENSE}.txt "$kotlin_notices/"

"$work/kotlinc/bin/kotlinc" -jvm-target 11 -no-stdlib -no-reflect \
    -classpath "$platform:$work/aar/classes.jar:$stdlib" -d "$work/app.jar" src/net/relayvpn/app/*.kt
"$tools/d8" --release --min-api "$min_sdk" --lib "$platform" --output "$work/dex" \
    "$work/app.jar" "$work/aar/classes.jar" "$stdlib"
"$tools/aapt2" link -I "$platform" --manifest AndroidManifest.xml -A "$work/notices" -o "$work/app.apk"
(cd "$work/dex"; zip -q "$work/app.apk" classes*.dex)
mv -- "$work/aar/jni" "$work/aar/lib"
(cd "$work/aar"; zip -q -0 -r "$work/app.apk" lib)
unsigned="$out/relay-vpn-unsigned.apk"
signed="$out/relay-vpn-debug.apk"
"$tools/zipalign" -f -P 16 4 "$work/app.apk" "$unsigned"

# A local test key only. Use your own release signing process for distribution.
key="$out/local-debug.p12"
if [[ ! -f "$key" ]]; then
    (umask 077; keytool -genkeypair -keystore "$key" -storetype PKCS12 \
        -storepass android -keypass android -alias debug -keyalg RSA -keysize 3072 \
        -validity 3650 -dname 'CN=Local Relay VPN Debug')
fi
"$tools/apksigner" sign --ks "$key" --ks-key-alias debug --ks-pass pass:android --out "$signed" "$unsigned"
"$tools/apksigner" verify "$signed"
"$tools/zipalign" -c -P 16 4 "$signed"
echo "$signed"
