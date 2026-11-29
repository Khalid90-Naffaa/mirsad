"""Gemini Developer API adapter: async, structured JSON, no invented confidence."""
import asyncio
import io
import threading
import time
import uuid

import httpx2
from google import genai
from google.genai import types, errors
from starlette.concurrency import run_in_threadpool

from backend.classification_contract import PROMPT_PATH, CATEGORIES, SCHEMA, ImageClassification

ERRORS = {
    'gemini_missing_key': (503, 'أضف GEMINI_API_KEY في ملف .env على السيرفر ثم أعد تشغيل مرصاد.'),
    'gemini_invalid_key': (503, 'مفتاح Gemini غير صالح أو لا يملك صلاحية الطلب. راجعه على السيرفر.'),
    'gemini_quota': (429, 'بلغ حساب Gemini حد الحصة أو معدل الطلبات. راجع حصة Google AI Studio والفوترة أو أعد المحاولة لاحقًا.'),
    'gemini_billing': (503, 'الفوترة أو الرصيد غير متاحين لطلب Gemini. راجع حساب Google AI Studio.'),
    'gemini_model': (503, 'النموذج غير متاح لهذا المفتاح. تحقق من GEMINI_MODEL وصلاحيات Gemini API.'),
    'gemini_timeout': (504, 'انتهت مهلة تحليل Gemini. أعد المحاولة لاحقًا.'),
    'gemini_busy': (429, 'يوجد تحليل جارٍ. انتظر انتهاءه قبل إعادة المحاولة.'),
    'gemini_connection': (503, 'تعذر الاتصال بخدمة Google Gemini. تحقق من اتصال السيرفر.'),
    'gemini_response': (502, 'نتيجة Gemini غير مكتملة أو محجوبة أو غير مطابقة للمخطط. أعد المحاولة.'),
    'gemini_request': (502, 'رفضت Google إعداد الطلب. راجع إعداد النموذج على السيرفر.'),
    'gemini_service': (503, 'خدمة Gemini غير متاحة حاليًا. أعد المحاولة لاحقًا.'),
}


class GeminiError(Exception):
    def __init__(self, code):
        self.code = code
        self.status_code, self.message = ERRORS[code]
        super().__init__(code)


def map_error(error):
    if isinstance(error, GeminiError):
        return error
    if isinstance(error, (asyncio.TimeoutError, httpx2.TimeoutException)):
        return GeminiError('gemini_timeout')
    if isinstance(error, httpx2.RequestError):
        return GeminiError('gemini_connection')
    if isinstance(error, errors.APIError):
        code = error.code
        message = str(getattr(error, 'message', '')).lower()  # internal only, never logged/returned
        if code == 429:
            return GeminiError('gemini_quota')
        if code == 402 or 'billing' in message or 'insufficient credit' in message:
            return GeminiError('gemini_billing')
        if code in (401, 403) or any(word in message for word in ('api_key_invalid', 'api key not valid', 'api key expired')):
            return GeminiError('gemini_invalid_key')
        if code == 404:
            return GeminiError('gemini_model')
        if code in (408, 504):
            return GeminiError('gemini_timeout')
        return GeminiError('gemini_request' if code == 400 else 'gemini_service')
    return GeminiError('gemini_service')


def image_bytes(image):
    prepared = image.copy()
    prepared.thumbnail((1568, 1568))
    output = io.BytesIO()
    prepared.save(output, 'JPEG', quality=90)
    return output.getvalue()


class GeminiClassifier:
    def __init__(self, api_key, model, client=None):
        self.model = model
        self.client = client
        self.root_client = None
        self.configured = bool(api_key and api_key.strip() and api_key != 'paste_your_key_here')
        self.ready = False
        self.model_access_verified = False
        self.analysis_request_tested = False
        self.error_code = None
        self.lock = threading.Lock()
        if self.configured and self.client is None:
            self.root_client = genai.Client(api_key=api_key.strip(), vertexai=False,
                http_options=types.HttpOptions(api_version='v1beta',
                    base_url='https://generativelanguage.googleapis.com', timeout=55000,
                    retry_options=types.HttpRetryOptions(attempts=1)))
            self.client = self.root_client.aio

    async def initialize(self):
        self.ready = False
        self.model_access_verified = False
        if not self.configured:
            self.error_code = 'gemini_missing_key'
            return
        try:
            info = await asyncio.wait_for(self.client.models.get(model=self.model), timeout=15)
            actions = info.supported_actions
            if actions and 'generateContent' not in actions:
                raise GeminiError('gemini_model')
            PROMPT_PATH.read_text(encoding='utf-8')
            self.ready = True
            self.model_access_verified = True
            self.error_code = None
        except Exception as error:
            self.error_code = map_error(error).code

    def status(self):
        error = GeminiError(self.error_code) if self.error_code else None
        return {'ready': self.ready, 'provider': 'gemini', 'mode': 'live', 'model': self.model,
                'categories': list(CATEGORIES), 'configured': self.configured,
                'model_access_verified': self.model_access_verified,
                'analysis_request_tested': self.analysis_request_tested,
                'review_required': True, 'confidence_available': False,
                'error_code': self.error_code, 'message': error.message if error else None}

    async def predict(self, image):
        if not self.ready:
            raise GeminiError(self.error_code or 'gemini_model')
        if not self.lock.acquire(blocking=False):
            raise GeminiError('gemini_busy')
        start = time.perf_counter()
        try:
            async with asyncio.timeout(60):
                data = await run_in_threadpool(image_bytes, image)
                response = await self.client.models.generate_content(
                    model=self.model,
                    contents=types.Content(role='user', parts=[
                        types.Part.from_bytes(data=data, mime_type='image/jpeg'),
                        types.Part.from_text(text='افحص الفئات الأربع وأعد النتيجة المنظمة مع سبب مختصر بالعربية.'),
                    ]),
                    config=types.GenerateContentConfig(
                        system_instruction=PROMPT_PATH.read_text(encoding='utf-8'),
                        response_mime_type='application/json', response_json_schema=SCHEMA,
                        max_output_tokens=1536, candidate_count=1,
                    ),
                )
                if not response.candidates or len(response.candidates) != 1 or response.candidates[0].finish_reason != types.FinishReason.STOP:
                    raise GeminiError('gemini_response')
                try:
                    classification = ImageClassification.model_validate_json(response.text or '')
                except ValueError:
                    raise GeminiError('gemini_response') from None
            self.analysis_request_tested = True
            return {**classification.model_dump(), 'provider': 'gemini', 'model': self.model,
                    'mode': 'live', 'review_required': True, 'request_id': uuid.uuid4().hex,
                    'processing_seconds': round(time.perf_counter()-start, 3)}
        except Exception as error:
            raise map_error(error) from None
        finally:
            self.lock.release()

    async def close(self):
        if self.client:
            await self.client.aclose()
        if self.root_client:
            self.root_client.close()
