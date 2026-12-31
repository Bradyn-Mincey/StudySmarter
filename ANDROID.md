# Android app

StudySmarter is currently a hosted Streamlit app. The Android project wraps that HTTPS deployment in a Capacitor WebView.

## Prerequisites

- Android Studio
- Android SDK Platform and Build Tools
- Java 21
- Node.js 20 or newer

## Build

1. Deploy StudySmarter to HTTPS.
2. Set the app URL:

```powershell
$env:STUDYSMARTER_URL = "https://your-studysmarter-domain.example"
npm install
npm run android:add
npm run android:build
```

For later builds, only run `npm run android:sync` and `npm run android:build`.

The debug APK is written to:

`android/app/build/outputs/apk/debug/app-debug.apk`

## Open in Android Studio

```powershell
npm run android:open
```
