# store/

ملفات Google Play مطلوبة في `Play Console` (Listing → Store listing → Graphics)، إن لم تكن قد حُددت بعد.

المواقع التقنية (لا ننشئها هنا لأن حساب Play غير متوفر):

- **512 × 1024 px** — أيقون التطبيق (`Play Console → Graphics → App icon`).
- **1024 × 500 px** — صورة مميزة للقائمة (`Feature graphic`).
- **512 × 384 px** — أيقون بحدود (monochrome icon) إن طُلبت.

الأيقونات الحالية مولّدة من `frontend/icon-512.png` و`android/res/mipmap-*/ic_launcher.png` بأسلوب Amiri (انظر `android\make_icons.py`).
