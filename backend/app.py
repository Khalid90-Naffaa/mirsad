"""Gemini-only image analysis API; uploads remain in memory."""

from __future__ import annotations

import io
import json
import os
import math
import time
from collections import deque
from contextlib import asynccontextmanager
from pathlib import Path
from dotenv import load_dotenv

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from PIL import Image, ImageOps, UnidentifiedImageError
from backend.gemini_classifier import GeminiClassifier, GeminiError
from backend.reports import auth_router, router as reports_router

# Decode images with Pillow before sending them to Gemini.
IMAGE_OPEN = Image.open


ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / '.env', override=False)
MAX_UPLOAD_BYTES = 10 * 1024 * 1024
MAX_PIXELS = 20_000_000

gemini_service = None


def _limit(name: str) -> int:
    """Read a non-negative limit from the environment; 0 disables it."""
    try:
        return max(0, int(os.environ.get(name, '0')))
    except ValueError:
        return 0


class UsageLimiter:
    """In-memory guard for a public demo so strangers cannot drain Gemini credit.

    Limits only successful-or-attempted analyses (POST /api/predict). Counts reset on restart,
    which is acceptable for a single-instance demo.
    """

    def __init__(self, per_client_hour: int, per_day: int, trust_proxy: bool):
        self.per_client_hour, self.per_day, self.trust_proxy = per_client_hour, per_day, trust_proxy
        self.clients: dict[str, deque] = {}
        self.day, self.day_count = None, 0

    def client_id(self, request) -> str:
        if self.trust_proxy:
            forwarded = request.headers.get('x-forwarded-for', '')
            if forwarded:
                return forwarded.split(',')[0].strip()
        return request.client.host if request.client else 'unknown'

    def check(self, request, now: float | None = None) -> str | None:
        now = time.time() if now is None else now
        today = time.strftime('%Y-%m-%d', time.gmtime(now))
        if today != self.day:
            self.day, self.day_count = today, 0
        if self.per_day and self.day_count >= self.per_day:
            return 'daily_limit'
        if self.per_client_hour:
            key = self.client_id(request)
            hits = self.clients.setdefault(key, deque())
            while hits and now - hits[0] >= 3600:
                hits.popleft()
            if len(hits) >= self.per_client_hour:
                return 'rate_limited'
            hits.append(now)
            if len(self.clients) > 10_000:
                for stale in [k for k, v in self.clients.items() if not v or now - v[-1] >= 3600]:
                    del self.clients[stale]
        self.day_count += 1
        return None


limiter = UsageLimiter(_limit('RASED_LIMIT_PER_HOUR'), _limit('RASED_LIMIT_PER_DAY'),
                       os.environ.get('RASED_TRUST_PROXY', '').lower() in {'1', 'true', 'yes'})
LIMIT_MESSAGES = {
    'rate_limited': 'وصلت للحد المسموح من التحليلات في هذه النسخة التجريبية. حاول بعد قليل.',
    'daily_limit': 'انتهى الحد اليومي للتحليلات في هذه النسخة التجريبية. حاول غدًا.',
}


@asynccontextmanager
async def lifespan(app):
    global gemini_service
    gemini_service = GeminiClassifier(os.environ.get('GEMINI_API_KEY', ''),
                                      os.environ.get('GEMINI_MODEL', 'gemini-3.5-flash-lite'))
    await gemini_service.initialize()
    try:
        yield
    finally:
        await gemini_service.close()


app = FastAPI(title="Mirsad — مرصاد", version="0.2.0", lifespan=lifespan)


@app.middleware("http")
async def limit_prediction_body(request, call_next):
    # Limit the full streamed multipart body, including clients without Content-Length.
    if request.url.path in {"/api/predict", "/api/reports"} and request.method == "POST":
        total = 0
        receive = request._receive
        async def bounded_receive():
            nonlocal total
            message = await receive()
            total += len(message.get("body", b""))
            if total > MAX_UPLOAD_BYTES + 64 * 1024:
                raise HTTPException(413, "حجم الطلب كبير جدًا.")
            return message
        request._receive = bounded_receive
        try:
            length = int(request.headers.get("content-length", "0"))
        except ValueError:
            return JSONResponse({"detail": "Invalid Content-Length"}, status_code=400)
        if length > MAX_UPLOAD_BYTES + 64 * 1024:
            return JSONResponse({"detail": "حجم الطلب كبير جدًا."}, status_code=413)
    return await call_next(request)
app.include_router(reports_router)
app.include_router(auth_router)
app.mount("/static", StaticFiles(directory=ROOT / "frontend"), name="static")


@app.get("/")
def index() -> FileResponse:
    return FileResponse(ROOT / "frontend" / "index.html")


@app.get("/api/health")
def health():
    if gemini_service is None:
        return JSONResponse({'ready': False, 'provider': 'gemini', 'error_code': 'gemini_service'}, status_code=503)
    state = gemini_service.status()
    return JSONResponse(state, status_code=200 if state['ready'] else 503)


@app.post("/api/predict")
async def predict(request: Request, file: UploadFile = File(...), location: str | None = Form(None)):
    try:
        if file.content_type not in {"image/jpeg", "image/png", "image/webp"}:
            raise HTTPException(415, "اختر صورة JPG أو PNG أو WebP.")
        if location:
            try:
                point = json.loads(location)
                if not isinstance(point, dict) or len(location) > 4096:
                    raise ValueError()
                address = point.get("address", "")
                if not isinstance(address, str) or len(address) > 1000:
                    raise ValueError()
                if "lat" in point or "lng" in point:
                    lat, lng = point["lat"], point["lng"]
                    if (isinstance(lat, bool) or isinstance(lng, bool)
                        or not isinstance(lat, (int, float)) or not isinstance(lng, (int, float))
                        or not math.isfinite(lat) or not math.isfinite(lng)
                        or not -90 <= lat <= 90 or not -180 <= lng <= 180):
                        raise ValueError()
            except (ValueError, KeyError, TypeError):
                raise HTTPException(422, "بيانات الموقع غير صالحة.") from None
        data = await file.read(MAX_UPLOAD_BYTES + 1)
        if len(data) > MAX_UPLOAD_BYTES:
            raise HTTPException(413, "حجم الصورة يتجاوز 10 ميغابايت.")
        try:
            with IMAGE_OPEN(io.BytesIO(data)) as raw:
                if raw.format not in {"JPEG", "PNG", "WEBP"}:
                    raise HTTPException(415, "صيغة الصورة غير مدعومة.")
                if raw.width * raw.height > MAX_PIXELS:
                    raise HTTPException(413, "أبعاد الصورة كبيرة جدًا.")
                rgb = ImageOps.exif_transpose(raw).convert("RGB")
        except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
            raise HTTPException(422, "تعذر قراءة الصورة. اختر ملف صورة سليمًا.") from None
        blocked = limiter.check(request)
        if blocked:
            raise HTTPException(429, detail={'code': blocked, 'message': LIMIT_MESSAGES[blocked]})
        try:
            if gemini_service is None:
                raise GeminiError('gemini_service')
            return await gemini_service.predict(rgb)
        except GeminiError as error:
            raise HTTPException(error.status_code, detail={'code': error.code, 'message': error.message}) from None
    finally:
        await file.close()


@app.get("/api/status")
def status() -> dict:
    return health()
