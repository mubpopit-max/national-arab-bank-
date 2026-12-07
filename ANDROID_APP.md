# PRO MASTER Android build

## App identity
- Display name: PRO MASTER
- Application ID: `com.promaster.store`
- Branch: `pro-master`
- Android source: `android/`

## Server configuration
Before producing a buyer APK, configure `android/update.json` with the buyer's HTTPS origin:
```json
{
  "latestVersionCode": 1,
  "latestVersionName": "1.0.0",
  "apkUrl": "",
  "serverUrl": "https://YOUR-BUYER-DOMAIN",
  "mandatory": false
}
```
Replace the example with the buyer's real domain. The current file intentionally leaves the server URL blank until the buyer's hosting and domain are provisioned. Do not ship an APK that points to the seller's old host.

## Debug build
The GitHub Actions workflow `.github/workflows/pro-master-android.yml` builds a debug APK for internal testing and uploads it as an Actions artifact. It is not a store-release build.

## Release signing
A buyer-controlled signing keystore is required. Keep it outside GitHub and store its passwords in a secure secret manager. The Gradle release task refuses to build without:
- `PROMASTER_KEYSTORE_PATH`
- `PROMASTER_KEYSTORE_PASSWORD`
- `PROMASTER_KEY_ALIAS`
- `PROMASTER_KEY_PASSWORD`

Never reuse the old Empire E-Story signing key or give the buyer a debug APK as a signed store release. A release keystore should be generated and transferred securely under the buyer's ownership.

See `HANDOVER_AR.md` for the full handover and deployment checklist.
