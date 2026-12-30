# حِبْر (Hibr) — تطبيق قراءة مانغا عربية خفيف

حِبْر مكتبة شخصية لقراءة المانغا المترجمة للعربية من مصدر **العاشق (3asq)** فقط.
تمت إزالة MangaDex والترجمة الآلية الثقيلة (OCR) لأن الفصول تصل مترجمة جاهزة.

## السرعة والخفة

- الصفحة الأولى تظهر فور وصولها: تُجلب الصفحات واحدة واحدة عند الطلب،
  وتُحمَّل الصفحات التالية مسبقًا في الخلفية (بدل تنزيل الفصل كاملًا أولًا).
- تخزين مؤقت في الذاكرة لنتائج البحث وقوائم الفصول وروابط الصفحات،
  واتصال HTTP واحد مجمّع (keep-alive) للمصدر.
- أغلفة البحث تُؤخذ من صفحة القائمة مباشرة دون جلب صفحة كل عمل.
- قائمة الفصول تُعرض على دفعات (60 فصلًا) حتى لا تثقل الواجهة.
- تبعيات خفيفة فقط في `requirements.txt` (بدون opencv/onnx/argos).

> **ملاحظة قانونية:** العاشق موقع تجميع ترجمات عربية غير رسمي ولا تابع له.
> المحتوى مملوك لأصحابه، والاستخدام شخصي.

## التشغيل

```powershell
pip install -r requirements.txt
python run.py
```

ثم افتح http://127.0.0.1:8000 — الاختبارات الخفيفة:
`python -m unittest tests.test_arabic_lite tests.test_accounts_home -v`

## الحسابات والصفحة الرئيسية

- صفحة رئيسية احترافية بأقسام: عمل مميز، **الأكثر شعبية** (ترتيب المصدر
  `m_orderby=views`)، **أحدث التحديثات**، تصنيفات، أكمل القراءة، مكتبتي
  والمفضلة — كلها من نداء واحد `GET /api/home` مع تخزين مؤقت.
- حسابات قرّاء: إنشاء حساب/تسجيل دخول (`/api/auth/*`)، كلمات المرور
  مشفرة بـ PBKDF2 وجلسات Bearer محفوظة مجزأة (hashed) في قاعدة البيانات.
- لكل حساب مكتبته الخاصة (أقرأها الآن/أنهيتها/أخطط لقراءتها + مفضلة)
  وتقدم قراءته وسجلّه (`/api/me/history`)، معزولًا عن باقي الحسابات.
- الزائر يتصفح ويبحث ويقرأ؛ الإضافة للمكتبة وحفظ التقدم يتطلبان حسابًا.
- **ترحيل البيانات القديمة:** أول حساب يُنشأ يرث المكتبة وتقدم القراءة
  السابقين (وضع المستخدم الواحد) حتى لا يضيع شيء، والحسابات التالية
  تبدأ نظيفة. حذف عمل من المكتبة يزيله من حسابك فقط.
- رمز `HIBR_ACCESS_PIN` ما زال يعمل، وتسجيل الدخول بحساب يغني عنه.

---
## الميزات

- مكتبة شخصية، بحث من المانغا أو من العاشق (المصدر العربي)، إضافة عمل من الرابط أو المعرّف أو دفعة (استيراد دفعة، حتى 50 رابطًا في كل سطر).
- مراقبة الفصول الجديدة (قاعدة البيانات `poll_minutes`, مفترض 20 دقيقة؛ أو جدولة خارجية عبر `/api/cron/poll`).
- ترجمة عربية لحوارات الفقاعات: حسب الترجمة الآلية (Google / MyMemory / Argos) أو مزوّد ذكاء اصطناعي مضبوط يدويًا (`/api/llm/test` مع Gemini/Groq/OpenRouter/DeepSeek/OpenAI/Ollama أو أي نقطة نهاية متوافقة مع OpenAI).
- إشعارات: مراقبة الخادم (`/api/notifications`) مع زر الإشعارات في الشريط، وعند استخدام التطبيق الأندرويد تصل كإشعارات النظام.
- قراءة دون اتصال: حفظ فصل كامل في جهازك (IndexedDB) واستخدامه في القارئ دون إنترنت.
- إعدادات: اختيار الخط العربي (Amiri/Bold أو غيره)، نموذج النصوص، سماحة النص، نمط النصوص، إعدادات المزوّد، إشعارات الجهاز، رابط سياسة الخصوصية (`/privacy`).
- حماية الوصول: `HIBR_ACCESS_PIN` (متاح عبر متغير بيئة؛ الرمز يُحفظ في المتصفح ويرسل كرأس `X-Hibr-Pin` أو `?pin=`).
- التنسيق (Typesetting): إزالة/استبدال نصوص الحوار داخل الفقاعات والحفاظ على الأعمال والفقاعات، دون لمس بقايا أخرى.

## هيكل المشروع

```
manga-flow/
├── start.bat, run.py          # تشغيل الخادم محليًا
├── requirements.txt
├── backend/                   # FastAPI backend
│   ├── app/                   # main.py, pipeline.py, asq.py, blobstore.py, models.py, database.py, mangadex.py, translator.py, glossary.py
│   └── assets/fonts/          # خطوط Amiri للترجمة
├── frontend/                  # الواجهة الويب (index.html, app.js, styles.css, sw.js, manifest.webmanifest, privacy.html)
├── android/                   # تطبيق Android (HibrActivity.java, AndroidManifest.xml, assets/)
├── tests/test_hibr.py         # الاختبارات
└── data/                      # مجلد البيانات المحلية
```

## التشغيل المحلي

1. `start.bat` (Windows) أو `.venv\Scripts\python.exe run.py` (Linux).
2. افتح http://127.0.0.1:8000.

## المتغيرات البيئية (اختيارية)

| المتغير | الوصف |
|---|---|
| `HIBR_DATABASE_URL` | قاعدة البيانات. الافتراضي `sqlite:///data/hibr.db`. لاستخدام PostgreSQL (Render): `postgres://...` أو `postgresql://...`. |
| `HIBR_DATA_DIR` | مجلد البيانات (`data/` اافتراضي). |
| `HIBR_ACCESS_PIN` | رمز حماية الخدمة. |
| `HIBR_CRON_TOKEN` | رمز المزامنة الخارجية (`GET|POST /api/cron/poll?token=`). |
| `HIBR_PERSIST_BLOBS` | `1` لتفعيل نسخ الأغلفة والصفحات في قاعدة البيانات (`hibr.blobstore`) حتى على Render؛ الافتراضي: مفعّل تلقائيًا مع PostgreSQL. |
| `HIBR_ASQ_BASE_URL` | إعادة كتابة العاشق (افتراضي `https://3asq.online`). |

## النشر على Render

يوجد `render.yaml` (Blueprint) لتعريف خدمة Web + قاعدة بيانات PostgreSQL:

```yaml
databases:
  - name: hibr-db
    plan: free

services:
  - type: web
    name: hibr
    runtime: python
    plan: free
    buildCommand: pip install -r requirements.txt
    startCommand: bash -c "cd backend && uvicorn app.main:app --host 0.0.0.0 --port $PORT"
    envVars:
      - key: PYTHON_VERSION
        value: "3.11"
      - key: DATABASE_URL
        fromDatabase:
          name: hibr-db
          property: connectionString
      - key: HIBR_PERSIST_BLOBS
        value: "1"
      - key: HIBR_CRON_TOKEN
        generateValue: true
      - key: HIBR_ACCESS_PIN
        generateValue: true
```

بعد النشر، احفظ رمز `HIBR_CRON_TOKEN` في GitHub Actions أو واجهة cron لتفعيل المزامنة الخارجية (رابط: `https://<servicedomain>/api/cron/poll?token=<رمز>`). رمز `HIBR_ACCESS_PIN` يُستخدم مرة واحدة عند الدخول إلى التطبيق.

## الخلطة الخارجية (cron)

```yaml
name: Hibr cron poll
on:
  schedule:
    - cron: "0 * * * *"
  workflow_dispatch:
jobs:
  poll:
    runs-on: ubuntu-latest
    steps:
      - run: curl -fsS "https://hibr.onrender.com/api/cron/poll?token=${{ secrets.HIBR_CRON_TOKEN }}" || exit 0
```

## الاختبارات

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

## التطبيق الأندرويد

يُبنى APK وAAB بتقريب من أدوات Android (aapt2/d8/zipalign/apksigner) وإدارة الإشعارات. الأوامر:

```powershell
# بعد تعديل frontend/ أو android/ -> انسخ الواجهة إلى android/assets ثم أعد البناء
.\.venv\Scripts\python.exe android\sync_assets.py
$env:JAVA_HOME = "C:\Program Files\Microsoft\jdk-17.0.20.8-hotspot"
.\.venv\Scripts\python.exe android\build.py
```

- `hibr.apk` في جذر المشروع (موجّه للـ WebView).
- `hibr.aab` للـ Google Play.
- الكود المصدر للـ Play يتطلب حساب Play (يُعدّل لديك أنت).

## السياسة — https://hibr.onrender.com/privacy

يشرح حِبْر البيانات التي يخزّنها (قائمة المكتبة، تقدّم القراءة، الإعدادات، الأغلفة وصفحات الفصول) ولماذا يُرسل نص الحوارات إلى مزوّد الترجمة، وملاحظة أن العاشق غير رسمي.
