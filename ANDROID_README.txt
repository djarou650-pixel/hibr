ملفات الإصدار:
- D:\manga-flow\hibr.apk : لتثبيت مباشر على Android (موقّع v1/v2/v3).
- D:\manga-flow\hibr.aab : حزمة Android App Bundle موقّعة للرفع على Google Play.

الـ APK يحتوي على ملفات الواجهة (index.html، app.js، styles.css، manifest.webmanifest، sw.js، الأيقونات) داخل مجلد assets، ويُحمّلها من متصفح WebView.

عنوان الخادم (للطلبات إلى الـ API) هو: https://hibr.onrender.com
(تم ضبطه في app.js عبر متغير HIBR_API_BASE من index.html).

ملاحظة: إذا غيّر عنوان الخادم لاحقًا، عدّل متغير HIBR_API_BASE في
D:\manga-flow\android\assets\index.html ثم أعد بناء APK/AAB.

مفتاح التوقيع: D:\manga-flow\android\hibr.keystore (alias: hibr، كلمة المرور: android).
احتفظ بهذا الملف؛ ستحتاجه لتوقيع أي تحديث مستقبلي على Google Play.

بناء AAB (يتطلب JDK 17 + bundletool):
1) aapt2 link --proto-format -o build\proto-base.apk --manifest AndroidManifest.xml -I <android-36\android.jar> --min-sdk-version 21 --target-sdk-version 36 --version-code 1 --version-name 1.0 -A assets build\compiled.zip
2) فك ضغط proto-base.apk إلى build\proto-module ثم:
   - انقل AndroidManifest.xml إلى manifest\AndroidManifest.xml
   - أضف dex\classes.dex (من d8) و resources.pb و assets\
3) اضغط محتويات proto-module إلى base.zip (المسارات في جذر الأرشيف)
4) java -jar bundletool.jar build-bundle --modules=base.zip --output=hibr.aab
5) jarsigner -keystore hibr.keystore -storepass android -keypass android hibr.aab hibr

لتثبيت APK على Android: فعّل تثبيت مصادر غير معروفة، ثم انقل الملف إلى الجهاز وانقر عليه.
