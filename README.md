<div align="center">

# مرصاد · Mirsad

**رصد التشوه البصري في الشوارع من صورة واحدة، باستخدام Google Gemini**

*Detecting visual pollution in street photos with Google Gemini*

![Python](https://img.shields.io/badge/Python-3.13-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.159-009688?logo=fastapi&logoColor=white)
![Gemini](https://img.shields.io/badge/Google%20Gemini-flash--lite-4285F4?logo=google&logoColor=white)
![Tailwind](https://img.shields.io/badge/Tailwind-4-06B6D4?logo=tailwindcss&logoColor=white)
![Leaflet](https://img.shields.io/badge/Leaflet-OpenStreetMap-199900?logo=leaflet&logoColor=white)

[العربية](#نظرة-عامة) · [English](#english)

</div>

---

## نظرة عامة

مرصاد تطبيق ويب يستقبل صورة لشارع أو موقع في المدينة، ويحدد هل فيها تشوه بصري، وما نوعه، مع سبب مكتوب.
يمكن إرفاق موقع الصورة اختياريًا (من GPS الجوال أو بتحديد نقطة على الخريطة) ليظهر مع النتيجة.

طُوّر المشروع خلال فترة تدريب في **إدارة التحول الرقمي بأمانة منطقة حائل**، بموافقة المشرف على استخدام نموذج جاهز بدل تدريب نموذج محلي.

### الفئات التي يرصدها

| الفئة | المعنى |
|---|---|
| `litter` | أكوام نفايات كبيرة وواضحة خارج الحاويات |
| `construction_debris` | مخلفات بناء وهدم وركام |
| `damaged_sidewalk` | أرصفة مكسورة أو هابطة أو ناقصة البلاط |
| `graffiti` | كتابات مشوِّهة على الجدران (تُميَّز عن اللوحات والجداريات المقصودة) |

قد تُرصد أكثر من فئة في الصورة الواحدة.

### النتيجة

| الحالة | اللون | المعنى |
|---|---|---|
| `clean` | 🟢 أخضر | لا يظهر تشوه بصري واضح |
| `visual_pollution` | 🔴 أحمر | رُصدت فئة أو أكثر |
| `uncertain` | 🟡 أصفر | الصورة لا تكفي للحكم، وتحتاج مراجعة بشرية |

لا يعرض التطبيق درجات ثقة رقمية ولا مربعات كشف، لأن النموذج لا يوفرها بشكل موثوق، فاخترنا عدم اختلاقها.

## المزايا

- رفع صورة بالسحب والإفلات أو من كاميرا الجوال، مع معاينة وحذف (JPG / PNG / WebP حتى 10MB).
- واجهة عربية وإنجليزية مع تبديل فوري بين RTL و LTR.
- وضع داكن افتراضي وزر للوضع الفاتح، والتفضيلات تُحفظ في المتصفح.
- مصممة للجوال أولًا، مع تركيز لوحة مفاتيح واضح وتباين جيد ودعم تقليل الحركة.
- **الموقع اختياري:** زر «استخدم موقعي»، أو تحديد نقطة يدويًا على الخريطة وتعديلها ومسحها، أو التحليل بدون موقع.
- رسائل واضحة لحالات المعالجة والخطأ وإعادة المحاولة.
- حد للطلبات في النسخة المنشورة يحمي رصيد Gemini من الاستهلاك.

## الخصوصية

- **الموقع لا يُرسل إلى Gemini.** يستلم Gemini الصورة والتعليمات فقط، والموقع يظهر مع النتيجة في المتصفح.
- الصور تُعالج في الذاكرة ولا تُحفظ على الخادم.
- مفتاح Gemini يبقى على الخادم فقط (ملف `.env` أو إعدادات الاستضافة)، ولا يصل للواجهة ولا يُرفع إلى Git.

## كيف يعمل

```mermaid
flowchart LR
    U[المستخدم<br/>صورة + موقع اختياري] --> F[الواجهة<br/>HTML + Tailwind + Leaflet]
    F -- الصورة فقط --> B[FastAPI<br/>/api/predict]
    B -- صورة + تعليمات --> G[Google Gemini]
    G -- JSON منظّم --> V[التحقق من الرد<br/>classification_contract.py]
    V --> F
    F --> R[النتيجة + السبب + الموقع]
```

1. الخادم يتحقق من نوع الملف وحجمه وأبعاده، ويصحح اتجاه الصورة.
2. يرسل الصورة مع التعليمات (`backend/prompts/visual_pollution_ar.txt`) إلى Gemini، ويطلب ردًا بصيغة JSON محددة.
3. يتحقق من الرد محليًا (`backend/classification_contract.py`)، وأي رد غير مطابق يُرفض ولا يُعرض.

## هيكل المشروع

```
backend/
  app.py                     واجهة FastAPI والمسارات وحد الطلبات
  gemini_classifier.py       الاتصال بـ Gemini ومعالجة الأخطاء
  classification_contract.py شكل الرد المسموح والتحقق منه
  serve.py                   مشغّل محلي لويندوز
  prompts/visual_pollution_ar.txt  تعليمات النموذج
frontend/index.html          الواجهة كاملة في صفحة واحدة
tests/                       فحوصات بدون طلبات مدفوعة
design-system/               مرجع التصميم
render.yaml                  إعداد النشر على Render
```

## المسارات (API)

| المسار | الوصف |
|---|---|
| `GET /` | الواجهة |
| `GET /api/health` | جاهزية الخادم والنموذج (لا يرسل صورة) |
| `GET /api/status` | مثل health |
| `POST /api/predict` | تحليل صورة (`file`، و`location` اختياري) |

## التشغيل محليًا (Windows)

المتطلبات: Python 3.13، ومفتاح من [Google AI Studio](https://aistudio.google.com/apikey).

```powershell
powershell -ExecutionPolicy Bypass -File .\setup_windows.ps1
copy .env.example .env
```

افتح `.env` وأضف مفتاحك في `GEMINI_API_KEY`، ثم شغّل `Start-Raased.cmd` وافتح http://127.0.0.1:8001.

على أنظمة أخرى:

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # أضف المفتاح
uvicorn backend.app:app --port 8001
```

### الإعدادات

| المتغير | الافتراضي | الوصف |
|---|---|---|
| `GEMINI_API_KEY` | — | مفتاح Gemini (مطلوب) |
| `GEMINI_MODEL` | `gemini-3.5-flash-lite` | النموذج |
| `RASED_PORT` | `8001` | منفذ التشغيل المحلي |
| `RASED_LIMIT_PER_HOUR` | `0` | أقصى تحليلات لكل جهاز في الساعة (0 = بدون حد) |
| `RASED_LIMIT_PER_DAY` | `0` | أقصى تحليلات للموقع كله في اليوم (0 = بدون حد) |
| `RASED_TRUST_PROXY` | `false` | `true` خلف خادم وسيط موثوق مثل Render |

## النشر

المشروع جاهز للنشر على [Render](https://render.com) عبر `render.yaml`:
أنشئ خدمة من الريبو (Blueprint)، وأضف `GEMINI_API_KEY` في إعدادات الخدمة. الحد الافتراضي في النسخة المنشورة 20 تحليلًا بالساعة لكل جهاز و200 في اليوم.

## الفحوصات

كلها تعمل بدون أي طلب مدفوع إلى Gemini:

```powershell
.venv-gemini\Scripts\python.exe -B -m unittest discover -s tests -p "test_*.py"
node tests\test_gemini_frontend.cjs
node tests\test_location_frontend.cjs
```

هذه فحوصات تكامل وسلوك، وليست قياسًا لدقة النموذج.

## الحدود

- الدقة تعتمد على Gemini. جُرّب يدويًا على صور حقيقية لكل فئة، لكن لا يوجد قياس دقة رسمي على مجموعة بيانات كبيرة.
- يحتاج اتصال إنترنت (Gemini، والخطوط، والخريطة).
- حد الطلبات يُحفظ في الذاكرة ويبدأ من جديد عند إعادة تشغيل الخادم، وهذا كافٍ لنسخة تجريبية.
- الحكم على الكتابات الجدارية وصفي فقط، ولا يحدد نظاميتها.

---

## English

**Mirsad** is a web app that analyses a single street photo and reports whether it shows visual pollution, which kind, and why.
It was built during a training period at the Digital Transformation Department of Hail Municipality, using Google Gemini instead of a locally trained model.

- **Categories:** large litter piles, construction debris, damaged sidewalks, and defacing graffiti. One image can show more than one.
- **Results:** `clean` (green), `visual_pollution` (red), and `uncertain` (yellow, needs human review). The app shows no fabricated confidence scores.
- **Interface:** Arabic and English with instant RTL/LTR switching, dark mode by default, mobile-first, and accessible.
- **Optional location:** device GPS, a manual map point, or none. The location is shown with the result and is **never sent to Gemini**.
- **Safety:** uploads stay in memory, the API key stays on the server, Gemini's JSON reply is validated locally, and per-device and daily limits protect API credit on the public demo.

**Stack:** Python 3.13, FastAPI, the official `google-genai` SDK, HTML, Tailwind, JavaScript, and Leaflet with OpenStreetMap.

**Run locally:** `pip install -r requirements.txt`, copy `.env.example` to `.env`, add `GEMINI_API_KEY`, then run `uvicorn backend.app:app --port 8001`.

**Tests (no paid requests):** `python -m unittest discover -s tests -p "test_*.py"`, plus the two Node frontend checks in `tests/`.
