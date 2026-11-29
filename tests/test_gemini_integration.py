"""Offline integration tests: real SDK over MockTransport, no paid API requests."""
import asyncio
import base64
import io
import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from google import genai
from google.genai import types
import httpx2
from PIL import Image
from backend.gemini_classifier import GeminiClassifier, GeminiError
from backend.classification_contract import ImageClassification
from backend import app as application


class IntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.result = {'label': 'clean', 'categories': [], 'reason': 'ط§ظ„ط±طµظٹظپ ظˆط§ط¶ط­ ظˆط³ظ„ظٹظ… ظˆظ„ط§ طھط¸ظ‡ط± ظ†ظپط§ظٹط§طھ ظ…ط±ظ…ظٹط©.'}
        self.sent = []
        self.error_status = None
        self.wait = None
        self.model_calls = 0
        self.stop_reason = 'STOP'
        self.supported = True
        async def handler(request):
            if request.method == 'GET':
                self.model_calls += 1
                return httpx2.Response(200, json={'name':'models/gemini-3.5-flash-lite', 'supportedGenerationMethods':['generateContent'] if self.supported else ['embedContent']})
            if self.wait:
                await self.wait.wait()
            if self.error_status:
                return httpx2.Response(self.error_status, json={'error':{'code':self.error_status, 'message':'billing unavailable' if self.error_status==402 else 'offline error', 'status':'UNKNOWN'}})
            self.sent.append(json.loads(request.content))
            return httpx2.Response(200, json={'candidates':[{'content':{'role':'model','parts':[{'text':json.dumps(self.result,ensure_ascii=False)}]},'finishReason':self.stop_reason}]})
        self.http = httpx2.AsyncClient(transport=httpx2.MockTransport(handler))
        self.root_sdk = genai.Client(api_key='offline-test-key', vertexai=False, http_options=types.HttpOptions(httpx_async_client=self.http,retry_options=types.HttpRetryOptions(attempts=1)))
        self.sdk = self.root_sdk.aio
        self.service = GeminiClassifier('offline-test-key', 'gemini-3.5-flash-lite', client=self.sdk)
        await self.service.initialize()

    async def asyncTearDown(self):
        await self.service.close()

    async def test_schema_three_labels_multiclass_and_no_confidence(self):
        for label, categories in [('clean', []), ('visual_pollution', ['litter', 'construction_debris', 'damaged_sidewalk', 'graffiti']), ('uncertain', [])]:
            self.result = {'label': label, 'categories': categories, 'reason': 'ط£ط¯ظ„ط© ط§ظ„طµظˆط±ط© ط§ظ„ط¸ط§ظ‡ط±ط© طھط³طھظ„ط²ظ… ظ‡ط°ظ‡ ط§ظ„ظ†طھظٹط¬ط©.'}
            value = await self.service.predict(Image.new('RGB', (40, 30)))
            self.assertEqual(value['label'], label)
            self.assertEqual(value['categories'], categories)
            self.assertEqual(value['provider'], 'gemini')
            self.assertNotIn('confidence', value)
            self.assertNotIn('boxes', value)
        request = self.sent[-1]
        self.assertEqual(request['generationConfig']['responseMimeType'], 'application/json')
        self.assertFalse(request['generationConfig']['responseJsonSchema']['additionalProperties'])
        self.assertEqual(request['contents'][0]['parts'][0]['inlineData']['mime_type'], 'image/jpeg')
        self.assertEqual(self.model_calls, 1)

    async def test_missing_key_and_gemini_model(self):
        missing = GeminiClassifier('', 'gemini-3.5-flash-lite')
        await missing.initialize()
        self.assertFalse(missing.ready)
        self.assertEqual(missing.status()['error_code'], 'gemini_missing_key')
        with self.assertRaises(GeminiError):
            await missing.predict(Image.new('RGB', (2, 2)))
        self.supported = False
        await self.service.initialize()
        self.assertFalse(self.service.ready)
        self.assertEqual(self.service.error_code, 'gemini_model')

    async def test_gemini_services_never_become_labels(self):
        for status, code in [(401, 'gemini_invalid_key'), (402, 'gemini_billing'), (404, 'gemini_model'),
                             (429, 'gemini_quota'), (500, 'gemini_service')]:
            self.error_status = status
            with self.assertRaises(GeminiError) as caught:
                await self.service.predict(Image.new('RGB', (5, 5)))
            self.assertEqual(caught.exception.code, code)
            self.assertNotIn('offline-test-key', caught.exception.message)
            self.assertFalse(self.service.lock.locked())

    async def test_invalid_semantics_and_extra_confidence_rejected(self):
        for value in [
            {'label': 'clean', 'categories': ['litter'], 'reason': 'ظ†طµ ط¹ط±ط¨ظٹ ظˆط§ط¶ط­.'},
            {'label': 'visual_pollution', 'categories': [], 'reason': 'ظ†طµ ط¹ط±ط¨ظٹ ظˆط§ط¶ط­.'},
            {'label': 'uncertain', 'categories': [], 'reason': 'ظ†طµ ط¹ط±ط¨ظٹ ظˆط§ط¶ط­.', 'confidence': .9},
            {'label': 'visual_pollution', 'categories': ['unsupported_category'], 'reason': 'ظ†طµ ط¹ط±ط¨ظٹ ظˆط§ط¶ط­.'},
            {'label': 'clean', 'categories': [], 'reason': 'English only reason'},
        ]:
            with self.assertRaises(ValueError):
                ImageClassification.model_validate(value)
        self.result = {'label': 'clean', 'categories': ['litter'], 'reason': 'ظ†طµ ط¹ط±ط¨ظٹ ظˆط§ط¶ط­.'}
        with self.assertRaises(GeminiError) as caught:
            await self.service.predict(Image.new('RGB', (5, 5)))
        self.assertEqual(caught.exception.code, 'gemini_response')
        self.stop_reason = 'MAX_TOKENS'
        with self.assertRaises(GeminiError):
            await self.service.predict(Image.new('RGB', (5, 5)))

    async def test_concurrent_duplicate_is_busy_and_loop_remains_responsive(self):
        self.wait = asyncio.Event()
        first = asyncio.create_task(self.service.predict(Image.new('RGB', (5, 5))))
        for _ in range(50):
            if self.service.lock.locked():
                break
            await asyncio.sleep(.001)
        with self.assertRaises(GeminiError) as caught:
            await self.service.predict(Image.new('RGB', (5, 5)))
        self.assertEqual(caught.exception.code, 'gemini_busy')
        self.wait.set()
        await first
        self.assertEqual(len(self.sent), 1)

    async def test_timeout_mapping(self):
        with patch.object(self.sdk.models, 'generate_content', side_effect=asyncio.TimeoutError):
            with self.assertRaises(GeminiError) as caught:
                await self.service.predict(Image.new('RGB', (5, 5)))
            self.assertEqual(caught.exception.code, 'gemini_timeout')

    async def test_connection_failure_and_blocked_output(self):
        with patch.object(self.sdk.models, 'generate_content', side_effect=httpx2.ConnectError('offline')):
            with self.assertRaises(GeminiError) as caught:
                await self.service.predict(Image.new('RGB', (5,5)))
            self.assertEqual(caught.exception.code, 'gemini_connection')
        self.stop_reason = 'SAFETY'
        with self.assertRaises(GeminiError) as caught:
            await self.service.predict(Image.new('RGB', (5,5)))
        self.assertEqual(caught.exception.code, 'gemini_response')

    async def test_actual_fastapi_route_exif_health_and_independent_startup(self):
        with patch.object(application, 'GeminiClassifier', return_value=self.service):
            async with application.app.router.lifespan_context(application.app):
                async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=application.app), base_url='http://offline') as client:
                    self.assertTrue((await client.get('/api/health')).json()['ready'])
                    image = Image.new('RGB', (20, 10), 'gray')
                    exif = Image.Exif(); exif[274] = 6
                    output = io.BytesIO(); image.save(output, 'JPEG', exif=exif)
                    response = await client.post('/api/predict', files={'file': ('photo.jpg', output.getvalue(), 'image/jpeg')},
                                                 data={'location': json.dumps({'lat':24.7, 'lng':46.6, 'address':'not sent externally'})})
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(response.json()['label'], 'clean')
                    self.assertNotIn('confidence', response.json())
                    payload = self.sent[-1]
                    self.assertNotIn('not sent externally', json.dumps(payload))
                    encoded = payload['contents'][0]['parts'][0]['inlineData']['data']
                    with Image.open(io.BytesIO(base64.urlsafe_b64decode(encoded))) as decoded:
                        self.assertEqual(decoded.size, (10, 20))
                        self.assertFalse(decoded.getexif())
                    corrupt = await client.post('/api/predict', files={'file':('bad.jpg', b'bad', 'image/jpeg')})
                    self.assertEqual(corrupt.status_code, 422)


if __name__ == '__main__':
    unittest.main()

