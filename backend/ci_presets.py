"""NUC native build commands shared with the rehearsal client."""

GATEWAY_BUILD = """
set -eu
export npm_config_registry=https://registry.npmmirror.com
export GOPROXY=https://mirrors.aliyun.com/goproxy/,https://goproxy.cn,https://proxy.golang.org
if [ -d /opt/goproxy ]; then export GOPROXY=file:///opt/goproxy,$GOPROXY; fi
export GOTOOLCHAIN=local
export GOFLAGS=-p=2
export MAKEFLAGS="GOCACHE_DIR=/opt/a2d-cache/go-build"
mkdir -p /opt/a2d-cache/go-build
mkdir -p .cache/go-build .cache/go-tmp
locks="$(sha256sum frontend/package-lock.json backend/go.mod backend/go.sum)"
npm --prefix frontend ci --no-audit --no-fund
npm --prefix frontend run build
go -C backend mod download
go -C backend mod verify
if ! GOFLAGS=-p=1 make test > /tmp/gateway-tests.log 2>&1; then
    grep -A 8 -E '(^FAIL|--- FAIL|panic:|^# )' /tmp/gateway-tests.log | head -150
    tail -20 /tmp/gateway-tests.log
    exit 1
fi
echo "Go tests passed: $(grep -c -- '--- PASS:' /tmp/gateway-tests.log)"
make build PLATFORM=linux-arm
make verify-release PLATFORM=linux-arm
test -s backend/internal/embeddedfe/dist/index.html
echo "$locks" | sha256sum -c -
"""

ANDROID_BUILD = """
set -eu
export CI=true FLUTTER_SUPPRESS_ANALYTICS=true
export PUB_HOSTED_URL=https://pub.flutter-io.cn
export FLUTTER_STORAGE_BASE_URL=https://storage.flutter-io.cn
for component in platforms/android-35/android.jar platforms/android-36/android.jar \
                 cmake/3.22.1/bin/cmake cmake/3.22.1/bin/ninja platform-tools/adb \
                 build-tools/36.0.0/aapt build-tools/36.0.0/apksigner ndk/28.2.13676358/source.properties; do
    test -s "$ANDROID_HOME/$component" || { echo "Android SDK 缺少 $component" >&2; exit 1; }
done
export GRADLE_USER_HOME="${GRADLE_USER_HOME:-$HOME/.gradle}"
mkdir -p "$GRADLE_USER_HOME/init.d"
export GRADLE_OPTS="-Dorg.gradle.workers.max=3 -Dorg.gradle.daemon=false -Dorg.gradle.jvmargs=-Xmx4g"
# Pub treats a change of registry as a change of package identity. Normalize
# just the default registry before resolution so the locked versions and
# checksums remain mandatory even on a fresh worker.
sed -i 's|url: "https://pub.dev"|url: "https://pub.flutter-io.cn"|g' pubspec.lock
lock="$(sha256sum pubspec.lock)"
flutter pub get --enforce-lockfile
echo "$lock" | sha256sum -c -
cat > "$GRADLE_USER_HOME/init.d/a2d-cn.gradle" <<'GRADLE'
gradle.beforeSettings { settings ->
    settings.pluginManagement.repositories {
        if (new File('/opt/maven').isDirectory()) { maven { url = 'file:///opt/maven' } }
        maven { url = 'https://maven.aliyun.com/repository/google' }
        maven { url = 'https://maven.aliyun.com/repository/gradle-plugin' }
        maven { url = 'https://maven.aliyun.com/repository/public' }
    }
    settings.dependencyResolutionManagement.repositories {
        if (new File('/opt/maven').isDirectory()) { maven { url = 'file:///opt/maven' } }
        maven { url = 'https://maven.aliyun.com/repository/google' }
        maven { url = 'https://maven.aliyun.com/repository/public' }
    }
}
gradle.beforeProject { project ->
    project.buildscript.repositories {
        if (new File('/opt/maven').isDirectory()) { maven { url = 'file:///opt/maven' } }
        maven { url = 'https://maven.aliyun.com/repository/google' }
        maven { url = 'https://maven.aliyun.com/repository/public' }
        maven { url = 'https://maven.aliyun.com/repository/gradle-plugin' }
    }
}
gradle.settingsEvaluated { settings ->
    if (settings.dependencyResolutionManagement.repositoriesMode.get().name() == 'PREFER_PROJECT') {
        // Root allprojects {} adds Maven Central to children before their
        // beforeProject hooks. Register mirrors before the root script runs.
        gradle.projectsLoaded { loaded ->
            loaded.rootProject.allprojects { project ->
                project.repositories {
                    if (new File('/opt/maven').isDirectory()) { maven { url = 'file:///opt/maven' } }
                    maven { url = 'https://maven.aliyun.com/repository/google' }
                    maven { url = 'https://maven.aliyun.com/repository/public' }
                }
            }
        }
    }
}
GRADLE
wrapper=android/gradle/wrapper/gradle-wrapper.properties
if grep -Fq 'services.gradle.org/distributions/gradle-9.1.0-all.zip' "$wrapper"; then
    sed -i 's|services.gradle.org/distributions/|mirrors.huaweicloud.com/gradle/|' "$wrapper"
    if ! grep -q '^distributionSha256Sum=' "$wrapper"; then
        echo >> "$wrapper"
        echo distributionSha256Sum=b84e04fa845fecba48551f425957641074fcc00a88a84d2aae5808743b35fc85 >> "$wrapper"
    fi
fi
export FEIGE_ANDROID_TEST_KEYSTORE=/run/qa/test.p12
test -s "$FEIGE_ANDROID_TEST_KEYSTORE" && test -s /run/qa/store-password || exit 1
FEIGE_ANDROID_TEST_STORE_PASSWORD="$(cat /run/qa/store-password)"
export FEIGE_ANDROID_TEST_STORE_PASSWORD
export FEIGE_ANDROID_TEST_KEY_ALIAS=feige-android-test
export FEIGE_ANDROID_BUILD_NUMBER="$1"
bash tools/build_apk.sh test
echo "$lock" | sha256sum -c -
"""

REHEARSAL_KEY = """#!/bin/sh
# Run once in a disposable worker with a dedicated, empty /run/qa tmpfs.
set -eu
test "$(stat -f -c %T /run/qa)" = tmpfs
cd /run/qa
test ! -e test.p12 && test ! -e store-password || exit 1
umask 077
head -c 36 /dev/urandom | base64 >store-password
keytool -genkeypair -alias feige-android-test -keyalg RSA -keysize 2048 \\
    -keystore test.p12 -storetype PKCS12 -storepass:file store-password \\
    -dname "CN=App2Docker isolated validation" -validity 2
keytool -exportcert -alias feige-android-test -keystore test.p12 \\
    -storepass:file store-password -file signer.der
sha256sum signer.der | cut -d' ' -f1
"""
