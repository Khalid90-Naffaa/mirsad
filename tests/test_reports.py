"""Offline tests for accounts and reports endpoints (no Gemini requests; temporary data folder)."""
import io
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import httpx2
from PIL import Image
from fastapi import FastAPI
from backend import reports

ADMIN = {'email': 'boss@example.test', 'password': 'admin-secret-1'}


def jpeg(size=(60, 40), exif_gps=False):
    out = io.BytesIO()
    image = Image.new('RGB', size, (120, 90, 60))
    if exif_gps:
        exif = Image.Exif()
        exif[0x8825] = {1: 'N', 2: (27.0, 31.0, 0.0)}
        image.save(out, 'JPEG', exif=exif)
    else:
        image.save(out, 'JPEG')
    return out.getvalue()


class ReportsTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {'RASED_DATA_DIR': self.tmp.name, 'RASED_ADMIN_EMAIL': 'Boss@Example.test',
                                           'RASED_ADMIN_PASSWORD': ADMIN['password']})
        self.env.start()
        reports._ip_hits['report'].clear()
        reports._ip_hits['auth'].clear()
        app = FastAPI()
        app.include_router(reports.router)
        app.include_router(reports.auth_router)
        self.client = httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url='http://offline')

    async def asyncTearDown(self):
        await self.client.aclose()
        self.env.stop()
        self.tmp.cleanup()

    async def register(self, name='سارة', email='sara@example.test', password='secret12'):
        return await self.client.post('/api/auth/register', json={'name': name, 'email': email, 'password': password})

    async def token(self, **kw):
        response = await self.register(**kw)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()['token']

    async def admin_token(self):
        response = await self.client.post('/api/auth/login', json=ADMIN)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.json()['user']['admin'])
        return response.json()['token']

    async def create(self, token, **fields):
        data = {'label': 'visual_pollution', 'categories': json.dumps(['litter', 'graffiti']),
                'reason': 'أكوام نفايات واضحة بجانب الرصيف.', 'model': 'gemini-test',
                'location_json': json.dumps({'lat': 27.52, 'lng': 41.69, 'address': 'حي تجريبي'}), 'note': 'قرب الحديقة'}
        data.update(fields)
        image = data.pop('image', jpeg())
        headers = {'X-Session-Token': token} if token else {}
        return await self.client.post('/api/reports', data=data, files={'file': ('p.jpg', image, 'image/jpeg')}, headers=headers)

    async def listing(self, token):
        return await self.client.get('/api/reports', headers={'X-Session-Token': token})

    async def test_register_login_me_logout(self):
        token = await self.token()
        me = (await self.client.get('/api/auth/me', headers={'X-Session-Token': token})).json()['user']
        self.assertEqual(me, {'name': 'سارة', 'email': 'sara@example.test', 'admin': False})
        self.assertEqual((await self.register(email='SARA@example.test')).status_code, 409)
        self.assertEqual((await self.client.post('/api/auth/login', json={'email': 'sara@example.test', 'password': 'wrong12'})).status_code, 401)
        login = await self.client.post('/api/auth/login', json={'email': ' Sara@Example.test ', 'password': 'secret12'})
        self.assertEqual(login.status_code, 200)
        self.assertNotEqual(login.json()['token'], token)
        await self.client.post('/api/auth/logout', headers={'X-Session-Token': token})
        self.assertEqual((await self.client.get('/api/auth/me', headers={'X-Session-Token': token})).status_code, 401)
        db = sqlite3.connect(Path(self.tmp.name) / 'reports.db')
        stored = db.execute('SELECT password FROM users').fetchone()[0]
        db.close()
        self.assertTrue(stored.startswith('scrypt$'))
        self.assertNotIn('secret12', stored)
        db_bytes = (Path(self.tmp.name) / 'reports.db').read_bytes()
        self.assertNotIn(login.json()['token'].encode(), db_bytes)

    async def test_auth_validation(self):
        self.assertEqual((await self.register(name='x')).status_code, 422)
        self.assertEqual((await self.register(email='not-an-email')).status_code, 422)
        self.assertEqual((await self.register(password='123')).status_code, 422)
        self.assertEqual((await self.client.post('/api/auth/register', json=['x'])).status_code, 422)
        self.assertEqual((await self.register(email=ADMIN['email'])).status_code, 409)  # admin email cannot be taken
        self.assertEqual((await self.client.get('/api/auth/me')).status_code, 401)

    async def test_each_user_sees_only_own_reports(self):
        sara, omar = await self.token(), await self.token(name='عمر', email='omar@example.test')
        first = await self.create(sara)
        self.assertEqual(first.status_code, 200, first.text)
        report_id = first.json()['id']
        await self.create(omar, label='clean', categories='[]', location_json='')
        mine = (await self.listing(sara)).json()
        self.assertFalse(mine['admin'])
        self.assertEqual([r['id'] for r in mine['reports']], [report_id])
        item = mine['reports'][0]
        self.assertEqual(item['categories'], ['litter', 'graffiti'])
        self.assertEqual((item['lat'], item['lng'], item['address'], item['note']), (27.52, 41.69, 'حي تجريبي', 'قرب الحديقة'))
        self.assertNotIn('reporter', item)
        # Same account on another device (new login) sees the same list.
        other_device = (await self.client.post('/api/auth/login', json={'email': 'sara@example.test', 'password': 'secret12'})).json()['token']
        self.assertEqual([r['id'] for r in (await self.listing(other_device)).json()['reports']], [report_id])
        theirs = (await self.listing(omar)).json()['reports']
        self.assertEqual(len(theirs), 1)
        self.assertIsNone(theirs[0]['lat'])

    async def test_admin_login_sees_all_with_reporter(self):
        sara = await self.token()
        await self.create(sara)
        await self.create(await self.token(name='عمر', email='omar@example.test'))
        admin = (await self.listing(await self.admin_token())).json()
        self.assertTrue(admin['admin'])
        self.assertEqual(len(admin['reports']), 2)
        self.assertIn('سارة · sara@example.test', [r['reporter'] for r in admin['reports']])
        wrong = await self.client.post('/api/auth/login', json={**ADMIN, 'password': 'nope-nope'})
        self.assertEqual(wrong.status_code, 401)
        with patch.dict(os.environ, {'RASED_ADMIN_PASSWORD': ''}):
            self.assertEqual((await self.client.post('/api/auth/login', json=ADMIN)).status_code, 401)

    async def test_admin_session_ends_when_env_cleared(self):
        token = await self.admin_token()
        with patch.dict(os.environ, {'RASED_ADMIN_EMAIL': ''}):
            self.assertEqual((await self.listing(token)).status_code, 401)

    async def test_image_access_and_exif_stripped(self):
        sara = await self.token()
        report_id = (await self.create(sara, image=jpeg((2400, 1200), exif_gps=True))).json()['id']
        own = await self.client.get(f'/api/reports/{report_id}/image', headers={'X-Session-Token': sara})
        self.assertEqual(own.status_code, 200)
        with Image.open(io.BytesIO(own.content)) as saved:
            self.assertLessEqual(max(saved.size), reports.MAX_SIDE)
            self.assertNotIn(0x8825, saved.getexif())
        omar = await self.token(name='عمر', email='omar@example.test')
        self.assertEqual((await self.client.get(f'/api/reports/{report_id}/image', headers={'X-Session-Token': omar})).status_code, 404)
        admin = await self.client.get(f'/api/reports/{report_id}/image', headers={'X-Session-Token': await self.admin_token()})
        self.assertEqual(admin.status_code, 200)
        self.assertEqual((await self.client.get(f'/api/reports/{report_id}/image')).status_code, 401)

    async def test_report_validation_and_login_required(self):
        sara = await self.token()
        self.assertEqual((await self.create(None)).status_code, 401)
        self.assertEqual((await self.create('x' * 40)).status_code, 401)
        self.assertEqual((await self.create(sara, label='fake')).status_code, 422)
        self.assertEqual((await self.create(sara, categories=json.dumps(['pothole']))).status_code, 422)
        self.assertEqual((await self.create(sara, label='clean')).status_code, 422)  # clean with categories
        self.assertEqual((await self.create(sara, location_json=json.dumps({'lat': 200, 'lng': 0}))).status_code, 422)
        self.assertEqual((await self.create(sara, note='x' * 501)).status_code, 422)
        self.assertEqual((await self.create(sara, image=b'not an image')).status_code, 422)
        self.assertEqual((await self.client.get('/api/reports')).status_code, 401)

    async def test_hourly_limits(self):
        sara = await self.token()
        with patch.object(reports, 'PER_USER_HOUR', 2):
            self.assertEqual((await self.create(sara)).status_code, 200)
            self.assertEqual((await self.create(sara)).status_code, 200)
            self.assertEqual((await self.create(sara)).status_code, 429)
            self.assertEqual((await self.create(await self.token(name='عمر', email='omar@example.test'))).status_code, 200)
        reports._ip_hits['auth'].clear()
        with patch.object(reports, 'AUTH_PER_IP_HOUR', 3):
            codes = [(await self.client.post('/api/auth/login', json={'email': 'a@b.cd', 'password': 'wrong12'})).status_code for _ in range(4)]
            self.assertEqual(codes, [401, 401, 401, 429])


if __name__ == '__main__':
    unittest.main()
