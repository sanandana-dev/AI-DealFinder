# Testing DealFinder On-Device (Phase 3 GATE)

Before building the full UI, this debug APK runs the **Fetch Test** screen directly on your Android phone so we can verify which retailers work with `native` vs `webview` from your real mobile/home IP.

---

## 1. Enable USB Debugging on Your Android Phone

1. Open **Settings → About phone** and tap **Build number** 7 times until you see *"You are now a developer!"*.
2. Go to **Settings → System → Developer options** (or **Additional settings → Developer options**).
3. Turn ON **USB debugging**.
4. Connect your phone to your Windows PC via USB cable and tap **Allow** on the *"Allow USB debugging?"* prompt.

---

## 2. Install the Debug APK from Windows PowerShell

Verify your phone is detected:
```powershell
adb devices
```
(If `adb` is not on your PATH, it is located at `$env:ANDROID_HOME\platform-tools\adb.exe`.)

Install the debug APK:
```powershell
cd mobile\app\android
.\gradlew.bat assembleDebug
adb install -r app\build\outputs\apk\debug\app-debug.apk
```

---

## 3. Run the GATE Fetch Test

Open **DealFinder** on your phone. You will see the **On-Device Fetch Test (GATE)** screen.

Run these 3 queries (tap each chip, then tap **Run Fetch Test**):
1. `iPhone 16 128GB`
2. `boAt Rockerz 450`
3. `Samsung 55 inch 4K TV`

After each run completes, tap **Copy report** and paste the copied report back into our chat.
We will use your real device results to lock in per-retailer strategies (`native`, `webview`, `native_then_webview`, or `linkout_only`) and fix any drifted selectors before Phase 4.
