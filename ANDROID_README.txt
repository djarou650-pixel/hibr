# حِبْر Android — بناء التطبيق

الطبقات البرمجية هي خلفية بسيطة: `HibrActivity` يفتح ملف `index.html` من ملفات `android/assets/` المقنّنة داخل الـ APK، ويفرض طلبات من `https://appassets.androidplatform.net/` عبر `shouldInterceptRequest` (وهذا يعطي الصفحة منشأ آمنًا، فيمكّن IndexedDB وlocalStorage للقراءة دون اتصال). الـ WebView يتصل بواجهة `window.HibrAndroid` (إشعارات) وعبر `window.HIBR_API_BASE` يحمي توجيه الـ API إلى الخادم (`https://hibr.onrender.com`).

المرجعية:
- Keystore: `android\hibr.keystore` (alias: hibr, كلمة المرور: android — لا تنسَه عند البناء).

أوامر البناء (من جذر المشروع):

```powershell
# بعد تعديل frontend/ أو android/ -> انسخ الواجهة إلى android/assets ثم أعد البناء
.\.venv\Scripts\python.exe android\sync_assets.py
$env:JAVA_HOME = "C:\Program Files\Microsoft\jdk-17.0.20.8-hotspot"
.\.venv\Scripts\python.exe android\build.py
```

- `hibr.apk` في جذر المشروع (موجّه للـ WebView).
- `hibr.aab` للـ Google Play.
- الدوال: `android\sync_assets.py` (نسخ الواجهة إلى `android\assets`), `android\make_icons.py` (أيقونات PWA والـ Android Launcher من خط Amiri)، `android\build.py` (البناء الكامل: aapt2 + javac + d8 + zipalign + apksigner + bundletool).

ملاحظات:
- ملفات الواجهة تُنسخ إلى `android/assets/` بعد أي تغيير في `frontend/`؛ النسخة الذكية تضيف `<script>window.HIBR_API_BASE = "https://hibr.onrender.com"; window.HIBR_NO_SW = true;</script>` قبل ملف `app.js`.
- التطبيق يطلب إذن الإشعارات (`POST_NOTIFICATIONS`) على أندرويد 13+، ويصنع قناة `hibr-updates`.
