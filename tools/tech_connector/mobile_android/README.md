# Tech Connector Android

Native Android WebView host for the first-party Tech Connector mobile client.
It opens `https://theentireworld.net/mobile/index.html`, accepts verified pairing links
for the official site or relay host, allows private-LAN HTTP pairing, and delegates every other
link to the user's browser.

## Build

Run `build_apk.ps1`. The script uses the installed Android SDK and Gradle,
builds and verifies a debug-signed APK, and copies the release artifact into
`tech_connector/dist/mobile/`.

The debug APK is intended for direct internal installation. An official build
must be invoked with `-Configuration Release` and these protected environment
variables:

- `TC_ANDROID_KEYSTORE`
- `TC_ANDROID_KEY_ALIAS`
- `TC_ANDROID_KEYSTORE_PASSWORD`
- `TC_ANDROID_KEY_PASSWORD`

The release build rejects missing signing configuration and Android's debug
certificate. A verified result is copied to
`tech_connector/mobile_apk/TechConnector-Mobile.apk`, which is the only APK the
desktop download QR and release packages expose. Keystores and passwords must
never be committed to this repository.

For a local Windows release workstation, run `configure_release_signing.ps1`
once. It creates the first-party signing key under the ignored
`tech_connector/.release-signing/` directory and protects its credential with
Windows account encryption. `build_apk.ps1 -Configuration Release` loads that
credential automatically when CI environment variables are not present. Back
up the entire `.release-signing` directory securely: losing this key prevents
future APKs from updating existing installations.
