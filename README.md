<div align="center">

# Mirsad · مرصاد

**AI-powered visual pollution detection for street photos, built with Google Gemini.**

![Python](https://img.shields.io/badge/Python-3.13-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.159-009688?logo=fastapi&logoColor=white)
![Google Gemini](https://img.shields.io/badge/Google%20Gemini-flash--lite-4285F4?logo=google&logoColor=white)
![Tailwind CSS](https://img.shields.io/badge/Tailwind%20CSS-4-06B6D4?logo=tailwindcss&logoColor=white)
![Leaflet](https://img.shields.io/badge/Leaflet-OpenStreetMap-199900?logo=leaflet&logoColor=white)
![Tests](https://img.shields.io/badge/tests-offline%20%26%20passing-brightgreen)

**[Live demo](https://mirsad-fri1.onrender.com)** · [Overview](#overview) · [Features](#features) · [Architecture](#architecture) · [Getting started](#getting-started) · [Deployment](#deployment) · [العربية](#نبذة-بالعربية)

<img src="assets/screenshots/desktop-full-en.png" alt="Mirsad web interface in English, dark mode" width="760">

</div>

## Overview

Mirsad (Arabic for *observatory*) lets anyone upload a photo of a street and get back a clear verdict: is there visual pollution, what kind, and why.
An optional location (device GPS or a point picked on a map) can be attached so the result can be traced back to a real place.

I built it during my training at the Digital Transformation Department of Hail Municipality, Saudi Arabia. The goal was a practical tool a municipality could use to triage citizen reports, so I chose a hosted multimodal model (Gemini) over training a local detector. That kept the system small, explainable and easy to maintain.

> **Disclaimer:** this is a student trainee project. It is not an official product of any government entity.

### What it detects

| Category | Meaning |
|---|---|
| `litter` | Large, clearly visible piles of waste outside bins |
| `construction_debris` | Construction and demolition waste, rubble |
| `damaged_sidewalk` | Broken, sunken or missing sidewalk tiles |
| `graffiti` | Defacing writing on walls (told apart from intentional murals and signage) |

One photo can contain more than one category.

### Results

| Status | Color | Meaning |
|---|---|---|
| `clean` | 🟢 Green | No clear visual pollution |
| `visual_pollution` | 🔴 Red | One or more categories detected |
| `uncertain` | 🟡 Yellow | Not enough evidence; needs human review |

Every result comes with a short written reason. **The app never shows made-up confidence scores or bounding boxes**: the model does not provide calibrated values, so it is better to show none than fake ones.

## Features

- **Upload:** drag and drop, file picker, or the phone camera, with preview and remove (JPG, PNG, WebP, up to 10 MB).
- **Bilingual UI:** Arabic and English with instant RTL/LTR switching.
- **Themes:** dark by default with a light mode; preferences are saved in the browser.
- **Mobile-first and accessible:** visible keyboard focus, strong contrast, reduced-motion support and SVG icons.
- **Optional location:** "Use my location" (GPS), a manual map point you can move or clear, or no location at all.
- **Clear states:** processing, errors and retry are all explicit and translated.
- **Reports (accounts):** after an analysis, a signed-in user can submit the result as a report with the photo, location and a note, and see their own reports in a table. An admin account (configured on the server) sees every report.
- **Cost protection:** per-device hourly limits and a daily cap protect the Gemini quota on the public demo.

<p align="center">
  <img src="assets/screenshots/mobile-dark-en.png" alt="Mobile view" height="520">
  &nbsp;
  <img src="assets/screenshots/desktop-light-ar.png" alt="Arabic interface in light mode" height="520">
</p>

## Privacy by design

- **The location never reaches Gemini.** Gemini receives only the image and the instructions; the location stays in the browser and is shown next to the result.
- Analysed images are processed in memory and are **not stored**. A photo is saved only when the user chooses to submit a report; the saved copy is re-encoded, which strips EXIF metadata such as embedded GPS.
- Account passwords are stored only as salted scrypt hashes, and session tokens only as SHA-256 hashes. Each user sees only their own reports.
- The API key lives only on the server (`.env` or the hosting dashboard). It is never sent to the browser and never committed.
- Text inside a photo is treated as image content, not as instructions to the model (prompt-injection guard).

## Architecture

```mermaid
flowchart LR
    U[User<br/>photo + optional location] --> F[Frontend<br/>HTML · Tailwind · Leaflet]
    F -- image only --> B[FastAPI<br/>POST /api/predict]
    B -- validate type, size, pixels<br/>fix EXIF orientation --> B
    B -- image + instructions --> G[Google Gemini<br/>structured JSON output]
    G --> V[Local validation<br/>classification_contract.py]
    V --> F
    F --> R[Verdict · categories · reason · location]
```

1. **Input validation:** the server checks the MIME type, real image format, file size and pixel count, and corrects the orientation.
2. **Model call:** the image is sent with a carefully scoped prompt (`backend/prompts/visual_pollution_ar.txt`) and a strict JSON schema, using the official `google-genai` SDK.
3. **Output validation:** the reply is checked against a Pydantic contract (`backend/classification_contract.py`). Anything that does not match is rejected, never shown.
4. **Usage limits:** an in-memory limiter blocks abuse before any paid request is made.

### Project structure

```
backend/
  app.py                       FastAPI app, routes, upload guards, usage limiter
  gemini_classifier.py         Gemini client, timeouts, error mapping
  classification_contract.py   Response schema and validation
  serve.py                     Local Windows launcher
  prompts/visual_pollution_ar.txt
frontend/
  index.html                   The whole UI in one file
tests/                         Offline tests (no paid requests)
assets/screenshots/            Images used in this README
design-system/                 Design reference
render.yaml                    One-click deployment on Render
```

### API

| Route | Description |
|---|---|
| `GET /` | Web interface |
| `GET /api/health` | Server and model readiness (does not analyze an image) |
| `GET /api/status` | Same as health |
| `POST /api/predict` | Analyze an image: multipart `file`, optional `location` JSON |
| `POST /api/auth/register` · `POST /api/auth/login` | Create an account or sign in (returns a session token) |
| `POST /api/reports` · `GET /api/reports` | Submit a report / list your reports (admin: all reports) |
| `GET /api/reports/{id}/image` | Report photo (owner or admin only) |

## Getting started

**Requirements:** Python 3.13 and a Gemini API key from [Google AI Studio](https://aistudio.google.com/apikey).

```bash
git clone https://github.com/Khalid90-Naffaa/mirsad.git
cd mirsad
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env               # then add your GEMINI_API_KEY
uvicorn backend.app:app --port 8001
```

Open http://127.0.0.1:8001.

On Windows you can instead run `setup_windows.ps1` once, then double-click `Start-Raased.cmd`.

### Configuration

| Variable | Default | Description |
|---|---|---|
| `GEMINI_API_KEY` | — | Gemini API key (required) |
| `GEMINI_MODEL` | `gemini-3.5-flash-lite` | Model name |
| `RASED_PORT` | `8001` | Local port used by the Windows launcher |
| `RASED_LIMIT_PER_HOUR` | `0` | Max analyses per device per hour (`0` = off) |
| `RASED_LIMIT_PER_DAY` | `0` | Max analyses for the whole site per day (`0` = off) |
| `RASED_TRUST_PROXY` | `false` | Set `true` behind a trusted proxy (e.g. Render) |
| `RASED_ADMIN_EMAIL` / `RASED_ADMIN_PASSWORD` | — | Admin sign-in that can see all reports (set them yourself) |
| `RASED_DATA_DIR` | `./data` | Where the SQLite database and report photos are stored |

## Deployment

**Live demo:** https://mirsad-fri1.onrender.com (free tier: the first visit after a quiet period can take about a minute to wake up).

The repository includes a [Render](https://render.com) blueprint (`render.yaml`):

1. In Render choose **New → Blueprint** and select this repository.
2. When asked, paste your `GEMINI_API_KEY` (it is stored by Render, not in the code).
3. Deploy. The public demo is limited to 20 analyses per device per hour and 200 per day.

## Testing

All tests run offline and never call the paid Gemini API:

```bash
python -m unittest discover -s tests -p "test_*.py"   # backend: SDK over a mock transport, limiter
node tests/test_gemini_frontend.cjs                     # frontend: categories, colors, no fake confidence
node tests/test_location_frontend.cjs                   # frontend: GPS, map point, location never uploaded
```

These are integration and behavior tests, not an accuracy benchmark.

## Limitations

- Accuracy depends on Gemini. The app was tested manually on real photos from every category, but there is no formal benchmark on a large labelled dataset.
- It needs an internet connection (Gemini, web fonts and map tiles).
- On Render's free plan the disk is not persistent, so accounts and reports in the live demo are reset on every deploy, restart or spin-down. A persistent disk (set `RASED_DATA_DIR`) or an external database is needed to keep them.
- Usage limits are kept in memory and reset when the server restarts, which is fine for a single-instance demo.
- Graffiti results only describe what is visible; they do not judge whether it is permitted.

## Author

**Khalid Naffaa Al Barrak** · [GitHub @Khalid90-Naffaa](https://github.com/Khalid90-Naffaa)

---

## نبذة بالعربية

**مرصاد** تطبيق ويب يحلل صورة الشارع ويحدد هل فيها تشوه بصري، ونوعه، مع سبب مكتوب، باستخدام Google Gemini.
طُوّر خلال فترة تدريبي في إدارة التحول الرقمي بأمانة منطقة حائل، وهو عمل طالب متدرب وغير تابع لأي جهة رسمية.

- **الفئات:** أكوام النفايات الكبيرة، ومخلفات البناء، والأرصفة المتضررة، والكتابات المشوِّهة على الجدران. ويمكن رصد أكثر من فئة في الصورة.
- **النتائج:** سليمة (أخضر)، أو تشوه بصري (أحمر)، أو غير مؤكدة (أصفر)، بدون درجات ثقة مختلقة.
- **الواجهة:** عربي وإنجليزي، ووضع داكن وفاتح، ومصممة للجوال أولًا.
- **الموقع اختياري:** من GPS الجوال أو بتحديد نقطة على الخريطة، و**لا يُرسل إلى Gemini**.
- **الأمان:** الصور لا تُحفظ، والمفتاح يبقى على الخادم، ورد النموذج يُتحقق منه محليًا، وفيه حد للطلبات يحمي الرصيد.
