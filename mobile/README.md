# Bifrost for Android

The dashboard on a phone: everything the web shows (panel, services with logs and a terminal,
nodes and their history, updates, storage, jobs, gateway, network, events, settings), plus the
notification inbox with push, and every write behind your fingerprint. Design and contracts:
[docs/notifications.md, F20](../docs/notifications.md#f20--android-app-mobile).

Capacitor 8 · Vue 3 · TypeScript · Pinia · vue-i18n (es, en) · Tailwind 4 ·
[Audhumla](https://github.com/zurdi15/audhumla) with the `bifrost` theme. The native side
(`android/app/src/main/java/dev/zurdi/bifrost/`) is Java.

## Install

1. A hub with OIDC (`BIFROST_OIDC_*`) and `BIFROST_PUBLIC_URL` set; the app signs in through
   your identity provider, like the dashboard.
2. Install the APK from this repository's `mobile-v*` releases, or follow the repository in
   [Obtainium](https://obtainium.imranr.dev/) with the asset filter `bifrost-mobile-.*\.apk`.
3. Install a UnifiedPush distributor — [ntfy](https://ntfy.sh/) from F-Droid or Play — for
   push. Without one the app still works; it just doesn't buzz.
4. Open the app and scan the QR in the dashboard's *Settings → Access → Phones* (or type the
   hub's address), sign in, allow notifications, pick the distributor. The app sends itself a
   test push to prove the whole path.

The phone must reach the hub (same network, VPN) to read and act; push arrives without it.

## Develop

```sh
npm ci
npm run dev       # the app in a browser on :5174 with a native shim; /api → VITE_HUB_PROXY (default :8000)
npm run test      # vitest
npm run build     # audhumla guard + vue-tsc + vite build
npx cap sync android
```

`src/utils/*`, `src/composables/useTailnetLayout.ts` and `src/api/hub-types.ts` are copies of
the web's files (`frontend/src/…`), checked byte for byte by the tests and kept out of Prettier:
change them in the web and copy them over. The web's strings come in under `web.` (`useWebT`).

In the browser, push reports *no distributor*, the vault is `localStorage` and the fingerprint
is a `confirm()`. Deep links can be replayed as `?link=dev.zurdi.bifrost://…`.

Android builds without a local SDK, in Docker (root because the Android Gradle plugin installs
build-tools into the image's SDK; the files are handed back):

```sh
docker run --rm -v "$PWD":/src -w /src/android ghcr.io/cirruslabs/android-sdk:36 \
  bash -c "./gradlew --no-daemon :app:lintDebug assembleDebug; chown -R $(id -u):$(id -g) /src/android"
adb install -r android/app/build/outputs/apk/debug/app-debug.apk
```

## Release

Bump `version` in `package.json`, commit, and push a `mobile-vX.Y.Z` tag that matches it.
[`mobile.yml`](../.github/workflows/mobile.yml) tests, builds, signs with the keystore from the
`BIFROST_ANDROID_*` secrets, and attaches `bifrost-mobile-vX.Y.Z.apk` to the tag's release
(creating it). `versionCode` = `MAJOR*10000 + MINOR*100 + PATCH`.

The keystore is not in the repository. Every update must be signed with the same key, so keep
a copy of it with your backups: losing it means uninstalling and reinstalling on every phone.
