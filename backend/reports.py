"""Local reports (بلاغات) and simple accounts: SQLite + saved images. No Gemini calls; location stays local.

Accounts: name + email + password (scrypt-hashed). Logging in returns a random session token
(only its SHA-256 is stored). A user sees only their own reports. The admin logs in through the
same form with RASED_ADMIN_EMAIL + RASED_ADMIN_PASSWORD from .env and sees every report; nothing
in the public UI mentions an admin.
"""

from __future__ import annotations

import hashlib
import hmac
import io
import json
import math
import os
import re
import secrets
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Body, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from PIL import Image, ImageOps, UnidentifiedImageError

ROOT = Path(__file__).resolve().parents[1]
MAX_UPLOAD_BYTES = 10 * 1024 * 1024
MAX_PIXELS = 20_000_000
MAX_SIDE = 1600
LABELS = {'clean', 'visual_pollution', 'uncertain'}
CATEGORIES = {'litter', 'construction_debris', 'damaged_sidewalk', 'graffiti'}
SESSION_RE = re.compile(r'^[A-Za-z0-9_-]{32,128}$')
EMAIL_RE = re.compile(r'^[^@\s]{1,64}@[^@\s]+\.[^@\s]{2,}$')
ID_RE = re.compile(r'^[A-Z0-9]{10}$')
SESSION_DAYS = 30
PER_USER_HOUR = 30
PER_IP_HOUR = 30        # report creation per network address
AUTH_PER_IP_HOUR = 30   # register/login attempts per network address

router = APIRouter(prefix='/api/reports')
auth_router = APIRouter(prefix='/api/auth')
_lock = threading.Lock()
_ip_hits: dict[str, dict[str, list[float]]] = {'report': {}, 'auth': {}}


def _client_ip(request: Request) -> str:
    if os.environ.get('RASED_TRUST_PROXY', '').lower() in {'1', 'true', 'yes'}:
        forwarded = request.headers.get('x-forwarded-for', '')
        if forwarded:
            return forwarded.split(',')[0].strip()
    return request.client.host if request.client else 'unknown'


def _ip_allowed(bucket: str, ip: str, now: float, limit: int) -> bool:
    table = _ip_hits[bucket]
    hits = [t for t in table.get(ip, []) if now - t < 3600]
    if len(hits) >= limit:
        table[ip] = hits
        return False
    hits.append(now)
    table[ip] = hits
    if len(table) > 10_000:
        for key in [k for k, v in table.items() if not v or now - v[-1] >= 3600]:
            del table[key]
    return True


def data_dir() -> Path:
    return Path(os.environ.get('RASED_DATA_DIR') or ROOT / 'data')


def _connect() -> sqlite3.Connection:
    base = data_dir()
    (base / 'report_images').mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(base / 'reports.db')
    db.row_factory = sqlite3.Row
    # reporter_hash: 'user:<id>' for accounts; older anonymous reports keep a SHA-256 token hash.
    db.executescript('''
        CREATE TABLE IF NOT EXISTS reports (
            id TEXT PRIMARY KEY, created_at TEXT NOT NULL, created_ts REAL NOT NULL,
            reporter_hash TEXT NOT NULL, label TEXT NOT NULL, categories TEXT NOT NULL,
            reason TEXT NOT NULL, model TEXT NOT NULL, lat REAL, lng REAL, address TEXT NOT NULL,
            note TEXT NOT NULL, image TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS reports_reporter ON reports(reporter_hash, created_ts);
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, email TEXT NOT NULL UNIQUE,
            password TEXT NOT NULL, created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS sessions (
            token_hash TEXT PRIMARY KEY, user_id INTEGER, is_admin INTEGER NOT NULL DEFAULT 0,
            created_ts REAL NOT NULL);''')
    return db


def _now_iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat(timespec='seconds')


def _hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return 'scrypt$' + salt.hex() + '$' + digest.hex()


def _check_password(password: str, stored: str) -> bool:
    try:
        _, salt, digest = stored.split('$')
        fresh = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1, dklen=32)
        return hmac.compare_digest(fresh.hex(), digest)
    except ValueError:
        return False


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _auth_error(code: str, message: str, status: int = 422):
    return HTTPException(status, detail={'code': code, 'message': message})


def _session(token: str | None) -> dict:
    """Return {'user_id', 'is_admin', 'name', 'email'} for a valid session, else 401."""
    if not token or not SESSION_RE.match(token):
        raise _auth_error('login_required', 'سجّل الدخول أولًا.', 401)
    db = _connect()
    try:
        row = db.execute('''SELECT s.user_id, s.is_admin, s.created_ts, u.name, u.email FROM sessions s
                            LEFT JOIN users u ON u.id = s.user_id WHERE s.token_hash=?''', (_token_hash(token),)).fetchone()
    finally:
        db.close()
    if row is None or time.time() - row['created_ts'] > SESSION_DAYS * 86400:
        raise _auth_error('login_required', 'انتهت الجلسة. سجّل الدخول مرة ثانية.', 401)
    if row['is_admin']:
        # Changing the admin email/password in .env must end the admin session.
        if not _admin_configured():
            raise _auth_error('login_required', 'انتهت الجلسة. سجّل الدخول مرة ثانية.', 401)
        return {'user_id': None, 'is_admin': True, 'name': 'Admin', 'email': os.environ['RASED_ADMIN_EMAIL'].strip().lower()}
    if row['name'] is None:
        raise _auth_error('login_required', 'سجّل الدخول أولًا.', 401)
    return {'user_id': row['user_id'], 'is_admin': False, 'name': row['name'], 'email': row['email']}


def _admin_configured() -> bool:
    return bool(os.environ.get('RASED_ADMIN_EMAIL', '').strip() and os.environ.get('RASED_ADMIN_PASSWORD', ''))


def _is_admin_login(email: str, password: str) -> bool:
    if not _admin_configured():
        return False
    email_ok = hmac.compare_digest(email.encode(), os.environ['RASED_ADMIN_EMAIL'].strip().lower().encode())
    password_ok = hmac.compare_digest(password.encode(), os.environ['RASED_ADMIN_PASSWORD'].encode())
    return email_ok and password_ok


def _new_session(db: sqlite3.Connection, user_id: int | None, is_admin: bool) -> str:
    token = secrets.token_urlsafe(32)
    now = time.time()
    db.execute('DELETE FROM sessions WHERE created_ts < ?', (now - SESSION_DAYS * 86400,))
    db.execute('INSERT INTO sessions VALUES (?,?,?,?)', (_token_hash(token), user_id, int(is_admin), now))
    db.commit()
    return token


def _clean_credentials(payload: dict, need_name: bool):
    if not isinstance(payload, dict):
        raise _auth_error('auth_invalid', 'البيانات غير صالحة.')
    name, email, password = payload.get('name', ''), payload.get('email', ''), payload.get('password', '')
    if not all(isinstance(v, str) for v in (name, email, password)):
        raise _auth_error('auth_invalid', 'البيانات غير صالحة.')
    name, email = name.strip(), email.strip().lower()
    if need_name and not 2 <= len(name) <= 60:
        raise _auth_error('name_invalid', 'اكتب اسمًا من حرفين إلى 60 حرفًا.')
    if len(email) > 254 or not EMAIL_RE.match(email):
        raise _auth_error('email_invalid', 'اكتب بريدًا إلكترونيًا صحيحًا.')
    if not 6 <= len(password) <= 128:
        raise _auth_error('password_invalid', 'كلمة المرور من 6 إلى 128 حرفًا.')
    return name, email, password


def _limit_auth(request: Request):
    if not _ip_allowed('auth', _client_ip(request), time.time(), AUTH_PER_IP_HOUR):
        raise _auth_error('auth_limit', 'محاولات كثيرة. حاول بعد قليل.', 429)


def _public_user(info: dict) -> dict:
    return {'name': info['name'], 'email': info['email'], 'admin': info['is_admin']}


@auth_router.post('/register')
def register(request: Request, payload: dict = Body(...)):
    _limit_auth(request)
    name, email, password = _clean_credentials(payload, need_name=True)
    admin_email = os.environ.get('RASED_ADMIN_EMAIL', '').strip().lower()
    with _lock:
        db = _connect()
        try:
            if (admin_email and email == admin_email) or db.execute('SELECT 1 FROM users WHERE email=?', (email,)).fetchone():
                raise _auth_error('email_taken', 'هذا البريد مسجّل. سجّل الدخول بدلًا من ذلك.', 409)
            cur = db.execute('INSERT INTO users (name, email, password, created_at) VALUES (?,?,?,?)',
                             (name, email, _hash_password(password), _now_iso(time.time())))
            token = _new_session(db, cur.lastrowid, False)
        finally:
            db.close()
    return {'token': token, 'user': {'name': name, 'email': email, 'admin': False}}


@auth_router.post('/login')
def login(request: Request, payload: dict = Body(...)):
    _limit_auth(request)
    _, email, password = _clean_credentials(payload, need_name=False)
    db = _connect()
    try:
        if _is_admin_login(email, password):
            return {'token': _new_session(db, None, True), 'user': {'name': 'Admin', 'email': email, 'admin': True}}
        row = db.execute('SELECT id, name, email, password FROM users WHERE email=?', (email,)).fetchone()
        if row is None or not _check_password(password, row['password']):
            raise _auth_error('login_failed', 'البريد أو كلمة المرور غير صحيحة.', 401)
        return {'token': _new_session(db, row['id'], False), 'user': {'name': row['name'], 'email': row['email'], 'admin': False}}
    finally:
        db.close()


@auth_router.get('/me')
def me(x_session_token: str | None = Header(None)):
    return {'user': _public_user(_session(x_session_token))}


@auth_router.post('/logout')
def logout(x_session_token: str | None = Header(None)):
    if x_session_token and SESSION_RE.match(x_session_token):
        db = _connect()
        try:
            db.execute('DELETE FROM sessions WHERE token_hash=?', (_token_hash(x_session_token),))
            db.commit()
        finally:
            db.close()
    return {'ok': True}


def _bad(message: str):
    return HTTPException(422, detail={'code': 'report_invalid', 'message': message})


def _parse_location(text: str | None):
    if not text:
        return None, None, ''
    try:
        point = json.loads(text)
        if len(text) > 4096 or not isinstance(point, dict):
            raise ValueError()
        address = point.get('address', '') or ''
        if not isinstance(address, str) or len(address) > 500:
            raise ValueError()
        lat = lng = None
        if 'lat' in point or 'lng' in point:
            lat, lng = point['lat'], point['lng']
            if (isinstance(lat, bool) or isinstance(lng, bool)
                    or not isinstance(lat, (int, float)) or not isinstance(lng, (int, float))
                    or not math.isfinite(lat) or not math.isfinite(lng)
                    or not -90 <= lat <= 90 or not -180 <= lng <= 180):
                raise ValueError()
        return lat, lng, address.strip()
    except (ValueError, KeyError, TypeError):
        raise _bad('بيانات الموقع غير صالحة.') from None


def _row(row: sqlite3.Row, admin: bool) -> dict:
    item = {k: row[k] for k in ('id', 'created_at', 'label', 'reason', 'model', 'lat', 'lng', 'address', 'note')}
    item['categories'] = json.loads(row['categories'])
    if admin:
        item['reporter'] = (row['user_name'] + ' · ' + row['user_email']) if row['user_name'] else None
    return item


@router.post('')
async def create_report(request: Request, file: UploadFile = File(...), label: str = Form(...), categories: str = Form('[]'),
                        reason: str = Form(''), model: str = Form(''), location_json: str | None = Form(None),
                        note: str = Form(''), x_session_token: str | None = Header(None)):
    try:
        info = _session(x_session_token)
        owner = 'user:' + str(info['user_id']) if info['user_id'] is not None else 'admin'
        if file.content_type not in {'image/jpeg', 'image/png', 'image/webp'}:
            raise HTTPException(415, 'اختر صورة JPG أو PNG أو WebP.')
        if label not in LABELS:
            raise _bad('نتيجة التحليل غير صالحة.')
        try:
            cats = json.loads(categories)
        except ValueError:
            raise _bad('الفئات غير صالحة.') from None
        if (not isinstance(cats, list) or len(cats) > 4 or len(set(map(str, cats))) != len(cats)
                or any(c not in CATEGORIES for c in cats) or (label == 'visual_pollution') != bool(cats)):
            raise _bad('الفئات غير صالحة.')
        if len(reason) > 600 or len(model) > 100 or len(note) > 500:
            raise _bad('النص أطول من المسموح.')
        lat, lng, address = _parse_location(location_json)
        data = await file.read(MAX_UPLOAD_BYTES + 1)
        if len(data) > MAX_UPLOAD_BYTES:
            raise HTTPException(413, 'حجم الصورة يتجاوز 10 ميغابايت.')
        try:
            with Image.open(io.BytesIO(data)) as raw:
                if raw.format not in {'JPEG', 'PNG', 'WEBP'}:
                    raise HTTPException(415, 'صيغة الصورة غير مدعومة.')
                if raw.width * raw.height > MAX_PIXELS:
                    raise HTTPException(413, 'أبعاد الصورة كبيرة جدًا.')
                image = ImageOps.exif_transpose(raw).convert('RGB')
        except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
            raise _bad('تعذر قراءة الصورة.') from None
        image.thumbnail((MAX_SIDE, MAX_SIDE))
        now = time.time()
        report_id = secrets.token_hex(5).upper()
        name = report_id + '.jpg'
        with _lock:
            db = _connect()
            try:
                recent = db.execute('SELECT COUNT(*) FROM reports WHERE reporter_hash=? AND created_ts>?',
                                    (owner, now - 3600)).fetchone()[0]
                if recent >= PER_USER_HOUR or not _ip_allowed('report', _client_ip(request), now, PER_IP_HOUR):
                    raise HTTPException(429, detail={'code': 'report_limit', 'message': 'وصلت للحد المسموح من البلاغات. حاول بعد قليل.'})
                # Re-encoding drops EXIF (including any GPS) from the saved copy.
                image.save(data_dir() / 'report_images' / name, 'JPEG', quality=85)
                created = _now_iso(now)
                db.execute('INSERT INTO reports VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)',
                           (report_id, created, now, owner, label, json.dumps(cats), reason.strip(), model.strip(),
                            lat, lng, address, note.strip(), name))
                db.commit()
            finally:
                db.close()
        return {'id': report_id, 'created_at': created}
    finally:
        await file.close()


SELECT_REPORTS = '''SELECT r.*, u.name AS user_name, u.email AS user_email FROM reports r
    LEFT JOIN users u ON r.reporter_hash = 'user:' || u.id'''


@router.get('')
def list_reports(x_session_token: str | None = Header(None)):
    info = _session(x_session_token)
    db = _connect()
    try:
        if info['is_admin']:
            rows = db.execute(SELECT_REPORTS + ' ORDER BY r.created_ts DESC LIMIT 500').fetchall()
        else:
            rows = db.execute(SELECT_REPORTS + ' WHERE r.reporter_hash=? ORDER BY r.created_ts DESC LIMIT 500',
                              ('user:' + str(info['user_id']),)).fetchall()
    finally:
        db.close()
    return {'admin': info['is_admin'], 'reports': [_row(r, info['is_admin']) for r in rows]}


@router.get('/{report_id}/image')
def report_image(report_id: str, x_session_token: str | None = Header(None)):
    if not ID_RE.match(report_id):
        raise HTTPException(404, 'البلاغ غير موجود.')
    info = _session(x_session_token)
    db = _connect()
    try:
        row = db.execute('SELECT reporter_hash, image FROM reports WHERE id=?', (report_id,)).fetchone()
    finally:
        db.close()
    if row is None or (not info['is_admin'] and row['reporter_hash'] != 'user:' + str(info['user_id'])):
        raise HTTPException(404, 'البلاغ غير موجود.')
    return FileResponse(data_dir() / 'report_images' / row['image'], media_type='image/jpeg',
                        headers={'Cache-Control': 'private, no-store'})
