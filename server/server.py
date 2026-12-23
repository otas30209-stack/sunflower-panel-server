#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from flask import Flask, request, jsonify
from flask_cors import CORS
import base64
import copy
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
from datetime import datetime
from io import BytesIO
from urllib import request as urlrequest
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlparse
from Crypto.Cipher import AES
from Crypto.Hash import SHA256
from Crypto.PublicKey import RSA
from Crypto.Signature import pss
from Crypto.Util.Padding import pad, unpad
from config import (
    HOST, PORT, ADMIN_TOKEN, SERVER_LICENSE_SECRET, SUPABASE_URL, SUPABASE_SERVICE_KEY,
    SUPABASE_BACKUP_URL, SUPABASE_BACKUP_SERVICE_KEY,
    CLOUDFLARE_D1_ACCOUNT_ID, CLOUDFLARE_D1_DATABASE_ID, CLOUDFLARE_D1_API_TOKEN,
    D1_STATE_API_URL, D1_STATE_API_TOKEN, ALLOWED_ORIGINS,
    USERS_FILE, LICENSES_FILE, NOTICE_FILE, LOGS_FILE, BOT_FILE,
    REVOKED_LICENSES_FILE, QUICK_LINKS_FILE,
    ADMIN_ALLOWED_IPS, SESSION_TTL_SECONDS, ADMIN_RATE_LIMIT_PER_MIN, AUTH_RATE_LIMIT_PER_MIN,
    TASKS_CONFIG_FILE, BANNED_UIDS_FILE, DEBUG_FILES_FILE,
    PYTHON_LICENSES_FILE, PYTHON_BUNDLE_FILE,
)

app = Flask(__name__)
CORS(app, resources={r"/*": {"origins": ALLOWED_ORIGINS or "*"}})

IV = b'dYQ9R99bkKLsLHad'
LICENSE_SECRET = hashlib.sha256((SERVER_LICENSE_SECRET or 'sunflower-default-secret').encode('utf-8')).digest()[:32]
DATA_SECRET = hashlib.sha256((str(SERVER_LICENSE_SECRET or 'sunflower-default-secret') + '|data').encode('utf-8')).digest()[:32]
MAX_SESSIONS_PER_USER = 20
pending_client_commands = []
pending_bot_commands = []
request_buckets = {}
python_auth_challenges = {}
python_sessions = {}
cloudflare_d1_table_ready = False
remote_state_cache = {}
remote_state_cache_lock = threading.RLock()
REMOTE_STATE_CACHE_TTL_SECONDS = 60
CRITICAL_REMOTE_STATE_KEYS = {'python_licenses', 'python_bundle'}
SUNFLOWER_D1_STATE_FALLBACK_URL = 'https://sunflower-d1-state.otas30209.workers.dev'
last_bot_status = {
    'updated_at': '',
    'status_text': 'Ready',
    'captcha_waiting': False,
    'captcha_game_id': None,
    'level_missing': False,
    'missing_level_info': {},
    'ready_games_count': 0,
    'total_loaded_games': 0,
    'total_played_games': 0,
    'total_power': 0,
    'history_count': 0,
}

DEFAULT_TASK_ROUTES = {
    'games_page': 'https://sunflower-land.com/',
    'preview_page': 'https://sunflower-land.com/',
    'status_page': 'https://sunflower-land.com/',
    'claim_pattern': '',
}


def normalize_license_token(value):
    """Remove wrapping/invisible copy artifacts without changing URL-safe Base64 data."""
    return re.sub(r'[^A-Za-z0-9_\-=]', '', str(value or ''))

REMOTE_STATE_KEYS = {
    str(USERS_FILE): 'users',
    str(LICENSES_FILE): 'licenses',
    str(NOTICE_FILE): 'notice',
    str(BOT_FILE): 'bot',
    str(REVOKED_LICENSES_FILE): 'revoked_licenses',
    str(QUICK_LINKS_FILE): 'quick_links',
    str(TASKS_CONFIG_FILE): 'tasks_config',
    str(BANNED_UIDS_FILE): 'banned_uids',
    str(DEBUG_FILES_FILE): 'debug_files',
    str(PYTHON_LICENSES_FILE): 'python_licenses',
    str(PYTHON_BUNDLE_FILE): 'python_bundle',
}

SUNFLOWER_RELEASE_PUBLIC_KEY = '''-----BEGIN PUBLIC KEY-----
MIIBojANBgkqhkiG9w0BAQEFAAOCAY8AMIIBigKCAYEAy2T3ZhRjiHYBfVaqMenv
20pTnFMQyGQ3Ff5CkDlFuPPnp+0SS5jSXi5yHcS37GkE/W18cSThunoGrnz4J0nF
s+4X37d+U0sHSf+44A3YOkrUwNIwWVrIYu70ySMNbDURxhThzwgm/dpp/pAatLpM
VCVCUxngZBbqpQd0e4Q5w7LQ5TIzGUI1TnRyFWiAaiW1WeGASa16CNcBfrZ6KPmi
zT/iM4sYG4nCfyZALwGrlsatuSIdPqaAAjxC7kciR/g7HqEoWLqygShM6BRd0W4y
Bdc2iA006aVOMvBpp1hGl6bn9dmd2h0IFUED+SnKqq00nrFqcg4jl4KJdcfvcqeq
yQ0CJHsstabHVsWhQTzJslVYmazEYlnmTIvjmRsFiOtF9I9V6n5ECtjByn4QPwhv
pezlzSMIBsHlbu0VSsWHv7W+QXoiO2nH94fyKKnyHX9VBItzrDecbcV9lLWnAd70
Iq0ihmvAmHJ5pAhc0I/6LK/FmyzcS6MVjN/z7VGhHDJNAgMBAAE=
-----END PUBLIC KEY-----'''

BOT_TELEGRAM_I18N = {
    'tr': {
        'menu_ready': '🎮 Sunflower kontrol menusu hazir.',
        'menu_hint': '🎮 Kontrol menusu altta hazir knk.',
        'status_button': '🎮 Bot Durumu',
        'start_button': '▶️ Başlat',
        'stop_button': '⏹️ Durdur',
        'screenshot_button': '📸 Ekran Al',
        'refresh_button': '🔄 Sayfa Yenile',
        'captcha_inline': '✅ Cozdum',
        'status_text': '📊 Durum\nHazir gorev: {ready}\nToplam islem: {played}\nToplam puan: {power}',
        'captcha_detected': '🚨 CAPTCHA algilandi! Gorev {game}\nCozduysen alttaki butona bas.',
        'captcha_solved': '✅ CAPTCHA cozuldu, devam komutu gonderildi.',
        'start_sent': '▶️ Baslat komutu gonderildi.',
        'stop_sent': '⏹️ Durdur komutu gonderildi.',
        'refresh_sent': '🔄 Sayfa yenile komutu gonderildi.',
        'screenshot_sent': '📸 Ekran alma komutu gonderildi.',
        'callback_ok': 'Tamam knk',
        'telegram_connected': '✅ Telegram baglandi. Bu script icin kontrol menusu aktif.',
        'screenshot_caption': 'Sunflower ekran goruntusu',
        'level_missing': '⚠️ LEVEL EKSIK! Gorev {game} level {level}'
    },
    'en': {
        'menu_ready': '🎮 Sunflower control menu is ready.',
        'menu_hint': '🎮 Control menu is ready below.',
        'status_button': '🎮 Bot Status',
        'start_button': '▶️ Start',
        'stop_button': '⏹️ Stop',
        'screenshot_button': '📸 Screenshot',
        'refresh_button': '🔄 Refresh Page',
        'captcha_inline': '✅ Solved',
        'status_text': '📊 Status\nReady tasks: {ready}\nTotal actions: {played}\nTotal score: {power}',
        'captcha_detected': '🚨 CAPTCHA detected! Task {game}\nPress the button below after solving it.',
        'captcha_solved': '✅ CAPTCHA solved, continue command sent.',
        'start_sent': '▶️ Start command sent.',
        'stop_sent': '⏹️ Stop command sent.',
        'refresh_sent': '🔄 Refresh page command sent.',
        'screenshot_sent': '📸 Screenshot command sent.',
        'callback_ok': 'Done',
        'telegram_connected': '✅ Telegram connected. Control menu is active for this script.',
        'screenshot_caption': 'Sunflower screenshot',
        'level_missing': '⚠️ MISSING LEVEL! Task {game} level {level}'
    }
}


def _mask_sensitive_text(text):
    text = str(text or '')
    text = re.sub(r'([A-Fa-f0-9]{24})', lambda m: m.group(1)[:4] + '***' + m.group(1)[-4:], text)
    text = re.sub(r'(\b\d{6,}\b)', lambda m: m.group(1)[:3] + '***' + m.group(1)[-2:], text)
    text = re.sub(r'(bot\d+:[A-Za-z0-9_-]+)', 'bot***', text)
    return text


def log_event(event):
    try:
        with open(LOGS_FILE, 'a', encoding='utf-8') as f:
            safe_event = _mask_sensitive_text(event)
            f.write(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {safe_event}\n")
    except Exception:
        pass


def _supabase_targets():
    targets = []
    seen = set()
    for name, url, key in (
        ('primary', SUPABASE_URL, SUPABASE_SERVICE_KEY),
        ('backup', SUPABASE_BACKUP_URL, SUPABASE_BACKUP_SERVICE_KEY),
    ):
        url = str(url or '').strip().rstrip('/')
        key = str(key or '').strip()
        if not url or not key or url in seen:
            continue
        seen.add(url)
        targets.append({'name': name, 'url': url, 'key': key})
    return targets


def _supabase_enabled():
    return bool(_supabase_targets())


def _supabase_headers(service_key):
    return {
        'apikey': service_key,
        'Authorization': f'Bearer {service_key}',
        'Content-Type': 'application/json'
    }


def _supabase_get_state(state_key, default):
    targets = _supabase_targets()
    if not targets:
        return default
    for target in targets:
        try:
            url = f"{target['url']}/rest/v1/app_state?key=eq.{quote(state_key)}&select=value"
            req = urlrequest.Request(url, headers=_supabase_headers(target['key']), method='GET')
            with urlrequest.urlopen(req, timeout=20) as resp:
                rows = json.loads(resp.read().decode('utf-8'))
            if rows and isinstance(rows, list):
                return rows[0].get('value', default)
        except Exception as e:
            log_event(f"Supabase load error [{target['name']}] ({state_key}): {e}")
    return default


def _supabase_set_state(state_key, value):
    targets = _supabase_targets()
    if not targets:
        return False
    saved_any = False
    body = json.dumps({
        'key': state_key,
        'value': value,
        'updated_at': datetime.now().isoformat()
    }).encode('utf-8')
    for target in targets:
        try:
            headers = _supabase_headers(target['key'])
            headers['Prefer'] = 'resolution=merge-duplicates'
            url = f"{target['url']}/rest/v1/app_state?on_conflict=key"
            req = urlrequest.Request(url, data=body, headers=headers, method='POST')
            with urlrequest.urlopen(req, timeout=20) as resp:
                resp.read()
            saved_any = True
        except Exception as e:
            log_event(f"Supabase save error [{target['name']}] ({state_key}): {e}")
    return saved_any


def _cloudflare_d1_enabled():
    return bool(CLOUDFLARE_D1_ACCOUNT_ID and CLOUDFLARE_D1_DATABASE_ID and CLOUDFLARE_D1_API_TOKEN)


def _cloudflare_d1_query(sql, params=None):
    account_id = quote(CLOUDFLARE_D1_ACCOUNT_ID, safe='')
    database_id = quote(CLOUDFLARE_D1_DATABASE_ID, safe='')
    url = f'https://api.cloudflare.com/client/v4/accounts/{account_id}/d1/database/{database_id}/query'
    body = json.dumps({'sql': sql, 'params': params or []}).encode('utf-8')
    headers = {
        'Authorization': f'Bearer {CLOUDFLARE_D1_API_TOKEN}',
        'Content-Type': 'application/json'
    }
    req = urlrequest.Request(url, data=body, headers=headers, method='POST')
    try:
        with urlrequest.urlopen(req, timeout=20) as resp:
            payload = json.loads(resp.read().decode('utf-8'))
    except HTTPError as e:
        detail = ''
        try:
            detail = e.read().decode('utf-8', errors='ignore')
        except Exception:
            detail = str(e)
        raise RuntimeError(f'Cloudflare D1 HTTP {e.code}: {detail[:1000]}')
    if not payload.get('success'):
        raise RuntimeError(json.dumps(payload.get('errors') or payload, ensure_ascii=False))
    result = payload.get('result') or []
    if isinstance(result, list):
        result = result[0] if result else {}
    if isinstance(result, dict) and not result.get('success', True):
        raise RuntimeError(json.dumps(result, ensure_ascii=False))
    return result if isinstance(result, dict) else {}


def _cloudflare_d1_ensure_table():
    global cloudflare_d1_table_ready
    if cloudflare_d1_table_ready:
        return
    _cloudflare_d1_query(
        'CREATE TABLE IF NOT EXISTS app_state ('
        '"key" TEXT PRIMARY KEY, '
        'value TEXT NOT NULL, '
        'updated_at TEXT NOT NULL'
        ')'
    )
    cloudflare_d1_table_ready = True


def _cloudflare_d1_get_state(state_key, default):
    if not _cloudflare_d1_enabled():
        return default
    try:
        _cloudflare_d1_ensure_table()
        result = _cloudflare_d1_query('SELECT value FROM app_state WHERE "key" = ? LIMIT 1', [state_key])
        rows = result.get('results') or []
        if not rows:
            return default
        raw_value = rows[0].get('value') if isinstance(rows[0], dict) else None
        return json.loads(raw_value) if isinstance(raw_value, str) else default
    except Exception as e:
        log_event(f'Cloudflare D1 load error ({state_key}): {e}')
        return default


def _cloudflare_d1_set_state(state_key, value):
    if not _cloudflare_d1_enabled():
        return False
    try:
        _cloudflare_d1_ensure_table()
        _cloudflare_d1_query(
            'INSERT INTO app_state ("key", value, updated_at) VALUES (?, ?, ?) '
            'ON CONFLICT("key") DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at',
            [state_key, json.dumps(value, ensure_ascii=False), datetime.now().isoformat()]
        )
        return True
    except Exception as e:
        log_event(f'Cloudflare D1 save error ({state_key}): {e}')
        return False


def _d1_state_enabled():
    return bool(D1_STATE_API_URL and (D1_STATE_API_TOKEN or ADMIN_TOKEN))


def _normalized_d1_state_url():
    value = str(D1_STATE_API_URL or '').strip().rstrip('/')
    # Render was once configured with the variable name itself instead of its
    # value. Keep the product-specific durable endpoint as a safe fallback so
    # license creation can never silently fall back to the ephemeral disk.
    if not value or value.upper() == 'D1_STATE_API_URL':
        return SUNFLOWER_D1_STATE_FALLBACK_URL
    if value and not value.lower().startswith(('http://', 'https://')):
        value = f'https://{value}'
    return value


def _d1_state_headers():
    token = str(D1_STATE_API_TOKEN or '').strip()
    if not token or token.upper() == 'D1_STATE_API_TOKEN':
        return {
            'X-Admin-Token': str(ADMIN_TOKEN or ''),
            'Content-Type': 'application/json'
        }
    return {
        'Authorization': f'Bearer {token}',
        'Content-Type': 'application/json'
    }


def _d1_get_state(state_key, default):
    if not _d1_state_enabled():
        return default
    try:
        url = f"{_normalized_d1_state_url()}/state/{quote(state_key)}"
        req = urlrequest.Request(url, headers=_d1_state_headers(), method='GET')
        with urlrequest.urlopen(req, timeout=20) as resp:
            payload = json.loads(resp.read().decode('utf-8') or '{}')
        if payload.get('success') and payload.get('found'):
            return payload.get('value', default)
    except Exception as e:
        log_event(f'D1 state load error ({state_key}): {e}')
    return default


def _d1_set_state(state_key, value):
    if not _d1_state_enabled():
        return False
    body = json.dumps({'value': value}).encode('utf-8')
    url = f"{_normalized_d1_state_url()}/state/{quote(state_key)}"
    for attempt in range(1, 4):
        try:
            req = urlrequest.Request(url, data=body, headers=_d1_state_headers(), method='PUT')
            with urlrequest.urlopen(req, timeout=20) as resp:
                payload = json.loads(resp.read().decode('utf-8') or '{}')
            if payload.get('success'):
                return True
            log_event(f'D1 state save rejected ({state_key}) attempt={attempt}: {payload}')
        except Exception as e:
            log_event(f'D1 state save error ({state_key}) attempt={attempt}: {e}')
        if attempt < 3:
            time.sleep(0.35 * attempt)
    return False


def _state_equal(left, right):
    try:
        return json.dumps(left, ensure_ascii=False, sort_keys=True, separators=(',', ':')) == json.dumps(
            right, ensure_ascii=False, sort_keys=True, separators=(',', ':')
        )
    except Exception:
        return left == right


def _cache_get_state(state_key):
    with remote_state_cache_lock:
        item = remote_state_cache.get(state_key)
        if not item or time.time() - float(item.get('saved_at') or 0) > REMOTE_STATE_CACHE_TTL_SECONDS:
            return None
        return copy.deepcopy(item.get('value'))


def _cache_set_state(state_key, value):
    with remote_state_cache_lock:
        remote_state_cache[state_key] = {'saved_at': time.time(), 'value': copy.deepcopy(value)}


def load_json(path, default):
    state_key = REMOTE_STATE_KEYS.get(str(path))
    if state_key:
        cached = _cache_get_state(state_key)
        if cached is not None:
            return cached
        remote = _cloudflare_d1_get_state(state_key, None)
        if remote is not None:
            _cache_set_state(state_key, remote)
            return remote
        remote = _d1_get_state(state_key, None)
        if remote is not None:
            _cache_set_state(state_key, remote)
            return remote
        remote = _supabase_get_state(state_key, None)
        if remote is not None:
            _cache_set_state(state_key, remote)
            return remote
    try:
        local = json.loads(path.read_text(encoding='utf-8'))
        if state_key:
            _cache_set_state(state_key, local)
        return local
    except Exception:
        return default


def save_json(path, data):
    state_key = REMOTE_STATE_KEYS.get(str(path))
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
    if state_key:
        saved_direct = _cloudflare_d1_set_state(state_key, data)
        saved_worker = _d1_set_state(state_key, data)
        saved_supabase = _supabase_set_state(state_key, data)
        remote_configured = _cloudflare_d1_enabled() or _d1_state_enabled() or _supabase_enabled()
        if state_key in CRITICAL_REMOTE_STATE_KEYS:
            if not remote_configured:
                raise RuntimeError(f'Kalici depo yapilandirilmamis: {state_key}')
            verified = False
            if saved_worker:
                verified = _state_equal(_d1_get_state(state_key, None), data)
            elif saved_direct:
                verified = _state_equal(_cloudflare_d1_get_state(state_key, None), data)
            elif saved_supabase:
                verified = _state_equal(_supabase_get_state(state_key, None), data)
            if not verified:
                raise RuntimeError(f'Kalici depo yazma dogrulamasi basarisiz: {state_key}')
        _cache_set_state(state_key, data)


def encrypt_secret_value(value):
    text = str(value or '').strip()
    if not text:
        return ''
    if text.startswith('enc:v1:'):
        return text
    iv = os.urandom(16)
    cipher = AES.new(DATA_SECRET, AES.MODE_CBC, iv)
    encrypted = cipher.encrypt(pad(text.encode('utf-8'), AES.block_size))
    return 'enc:v1:' + base64.b64encode(iv + encrypted).decode('utf-8')


def decrypt_secret_value(value):
    text = str(value or '').strip()
    if not text:
        return ''
    if not text.startswith('enc:v1:'):
        return text
    try:
        raw = base64.b64decode(text.split(':', 2)[2])
        iv = raw[:16]
        data = raw[16:]
        cipher = AES.new(DATA_SECRET, AES.MODE_CBC, iv)
        return unpad(cipher.decrypt(data), AES.block_size).decode('utf-8')
    except Exception:
        return ''


def uid_hash_text(uid):
    return hashlib.sha256((str(uid or '').strip().lower() + '|uid').encode('utf-8')).hexdigest()


def _decode_license_row(row):
    row = dict(row or {})
    row['uid'] = decrypt_secret_value(row.get('uid'))
    row['telegram_token'] = decrypt_secret_value(row.get('telegram_token'))
    row['telegram_chat_id'] = decrypt_secret_value(row.get('telegram_chat_id'))
    return row


def _encode_license_row(row):
    row = dict(row or {})
    raw_uid = str(row.get('uid') or '').strip().lower()
    row['uid_hash'] = uid_hash_text(raw_uid) if raw_uid else ''
    row['uid'] = encrypt_secret_value(raw_uid)
    row['telegram_token'] = encrypt_secret_value(row.get('telegram_token'))
    row['telegram_chat_id'] = encrypt_secret_value(row.get('telegram_chat_id'))
    return row


def _decode_user_row(row):
    row = dict(row or {})
    row['uid'] = decrypt_secret_value(row.get('uid'))
    return row


def _encode_user_row(row):
    row = dict(row or {})
    raw_uid = str(row.get('uid') or '').strip().lower()
    row['uid_hash'] = uid_hash_text(raw_uid) if raw_uid else ''
    row['uid'] = encrypt_secret_value(raw_uid)
    return row


def load_users():
    data = load_json(USERS_FILE, {})
    if not isinstance(data, dict):
        return {}
    decoded = {}
    for storage_key, row in data.items():
        row = _decode_user_row(row)
        uid = str(row.get('uid') or '').strip().lower() or str(storage_key or '').strip().lower()
        if uid:
            decoded[uid] = row
    return decoded


def save_users(data):
    payload = data if isinstance(data, dict) else {}
    encoded = {}
    for uid, row in payload.items():
        row = dict(row or {})
        row['uid'] = str(row.get('uid') or uid or '').strip().lower()
        key = uid_hash_text(row['uid']) if row['uid'] else str(uid or '').strip().lower()
        encoded[key] = _encode_user_row(row)
    save_json(USERS_FILE, encoded)


def load_licenses():
    data = load_json(LICENSES_FILE, {})
    if not isinstance(data, dict):
        return {}
    return {lid: _decode_license_row(row) for lid, row in data.items()}


def save_licenses(data):
    payload = data if isinstance(data, dict) else {}
    save_json(LICENSES_FILE, {lid: _encode_license_row(row) for lid, row in payload.items()})


def load_notice():
    data = load_json(NOTICE_FILE, {'id': '', 'text': '', 'created_at': '', 'links': {}, 'links_active': False})
    if not isinstance(data, dict):
        data = {'id': '', 'text': '', 'created_at': '', 'links': {}, 'links_active': False}
    data.setdefault('links', {})
    data.setdefault('links_active', False)
    return data


def save_notice(data):
    payload = data if isinstance(data, dict) else {'id': '', 'text': '', 'created_at': '', 'links': {}, 'links_active': False}
    payload.setdefault('links', {})
    payload.setdefault('links_active', False)
    save_json(NOTICE_FILE, payload)


def load_quick_links():
    data = load_json(QUICK_LINKS_FILE, {
        'active': False,
        'telegram': '', 'youtube': '', 'login': '', 'normal': '', 'error_link': '',
        'login_telegram': '', 'login_youtube': '', 'login_normal': '',
        'login_telegram_enabled': False, 'login_youtube_enabled': False, 'login_normal_enabled': False,
        'key_telegram': '', 'key_youtube': '', 'key_normal': '', 'key_error_link': '', 'key_warning_text': 'LUTFEN YONETICIDEN KEY TALEP EDINIZ',
        'key_telegram_enabled': False, 'key_youtube_enabled': False, 'key_normal_enabled': False,
        'telegram_screen_telegram': '', 'telegram_screen_youtube': '', 'telegram_screen_normal': '',
        'telegram_screen_telegram_enabled': False, 'telegram_screen_youtube_enabled': False, 'telegram_screen_normal_enabled': False,
        'show_key_telegram': False
    })
    src = data or {}
    return {
        'active': bool(src.get('active', False)),
        'telegram': str(src.get('telegram') or '').strip(),
        'youtube': str(src.get('youtube') or '').strip(),
        'login': str(src.get('login') or '').strip(),
        'normal': str(src.get('normal') or '').strip(),
        'error_link': str(src.get('error_link') or '').strip(),
        'login_telegram': str(src.get('login_telegram') or '').strip(),
        'login_youtube': str(src.get('login_youtube') or '').strip(),
        'login_normal': str(src.get('login_normal') or '').strip(),
        'login_telegram_enabled': bool(src.get('login_telegram_enabled', False)),
        'login_youtube_enabled': bool(src.get('login_youtube_enabled', False)),
        'login_normal_enabled': bool(src.get('login_normal_enabled', False)),
        'key_telegram': str(src.get('key_telegram') or '').strip(),
        'key_youtube': str(src.get('key_youtube') or '').strip(),
        'key_normal': str(src.get('key_normal') or '').strip(),
        'key_telegram_enabled': bool(src.get('key_telegram_enabled', False)),
        'key_youtube_enabled': bool(src.get('key_youtube_enabled', False)),
        'key_normal_enabled': bool(src.get('key_normal_enabled', False)),
        'key_error_link': str(src.get('key_error_link') or '').strip(),
        'key_warning_text': str(src.get('key_warning_text') or 'LUTFEN YONETICIDEN KEY TALEP EDINIZ').strip(),
        'telegram_screen_telegram': str(src.get('telegram_screen_telegram') or '').strip(),
        'telegram_screen_youtube': str(src.get('telegram_screen_youtube') or '').strip(),
        'telegram_screen_normal': str(src.get('telegram_screen_normal') or '').strip(),
        'telegram_screen_telegram_enabled': bool(src.get('telegram_screen_telegram_enabled', False)),
        'telegram_screen_youtube_enabled': bool(src.get('telegram_screen_youtube_enabled', False)),
        'telegram_screen_normal_enabled': bool(src.get('telegram_screen_normal_enabled', False)),
        'show_key_telegram': bool(src.get('show_key_telegram', False)),
    }


def save_quick_links(data):
    src = data or {}
    save_json(QUICK_LINKS_FILE, {
        'active': bool(src.get('active', False)),
        'telegram': str(src.get('telegram') or '').strip(),
        'youtube': str(src.get('youtube') or '').strip(),
        'login': str(src.get('login') or '').strip(),
        'normal': str(src.get('normal') or '').strip(),
        'error_link': str(src.get('error_link') or '').strip(),
        'login_telegram': str(src.get('login_telegram') or '').strip(),
        'login_youtube': str(src.get('login_youtube') or '').strip(),
        'login_normal': str(src.get('login_normal') or '').strip(),
        'login_telegram_enabled': bool(src.get('login_telegram_enabled', False)),
        'login_youtube_enabled': bool(src.get('login_youtube_enabled', False)),
        'login_normal_enabled': bool(src.get('login_normal_enabled', False)),
        'key_telegram': str(src.get('key_telegram') or '').strip(),
        'key_youtube': str(src.get('key_youtube') or '').strip(),
        'key_normal': str(src.get('key_normal') or '').strip(),
        'key_telegram_enabled': bool(src.get('key_telegram_enabled', False)),
        'key_youtube_enabled': bool(src.get('key_youtube_enabled', False)),
        'key_normal_enabled': bool(src.get('key_normal_enabled', False)),
        'key_error_link': str(src.get('key_error_link') or '').strip(),
        'key_warning_text': str(src.get('key_warning_text') or 'LUTFEN YONETICIDEN KEY TALEP EDINIZ').strip(),
        'telegram_screen_telegram': str(src.get('telegram_screen_telegram') or '').strip(),
        'telegram_screen_youtube': str(src.get('telegram_screen_youtube') or '').strip(),
        'telegram_screen_normal': str(src.get('telegram_screen_normal') or '').strip(),
        'telegram_screen_telegram_enabled': bool(src.get('telegram_screen_telegram_enabled', False)),
        'telegram_screen_youtube_enabled': bool(src.get('telegram_screen_youtube_enabled', False)),
        'telegram_screen_normal_enabled': bool(src.get('telegram_screen_normal_enabled', False)),
        'show_key_telegram': bool(src.get('show_key_telegram', False)),
    })


def load_revoked_licenses():
    data = load_json(REVOKED_LICENSES_FILE, [])
    return data if isinstance(data, list) else []


def save_revoked_licenses(items):
    save_json(REVOKED_LICENSES_FILE, items if isinstance(items, list) else [])


def load_banned_uids():
    data = load_json(BANNED_UIDS_FILE, {})
    if isinstance(data, list):
        data = {str(uid or '').strip().lower(): {'uid': str(uid or '').strip().lower(), 'status': 'banned'} for uid in data}
    if not isinstance(data, dict):
        return {}
    normalized = {}
    for uid, row in data.items():
        key = str((row or {}).get('uid') or uid or '').strip().lower()
        if not key:
            continue
        normalized[key] = {
            'uid': key,
            'status': 'banned',
            'reason': str((row or {}).get('reason') or 'admin').strip(),
            'created_at': str((row or {}).get('created_at') or datetime.now().isoformat()),
            'license_id': str((row or {}).get('license_id') or '').strip(),
            'client_name': str((row or {}).get('client_name') or '').strip(),
        }
    return normalized


def save_banned_uids(items):
    payload = items if isinstance(items, dict) else {}
    normalized = {}
    for uid, row in payload.items():
        key = str((row or {}).get('uid') or uid or '').strip().lower()
        if not key:
            continue
        normalized[key] = {
            'uid': key,
            'status': 'banned',
            'reason': str((row or {}).get('reason') or 'admin').strip(),
            'created_at': str((row or {}).get('created_at') or datetime.now().isoformat()),
            'license_id': str((row or {}).get('license_id') or '').strip(),
            'client_name': str((row or {}).get('client_name') or '').strip(),
        }
    save_json(BANNED_UIDS_FILE, normalized)


def is_banned_uid(uid):
    uid = str(uid or '').strip().lower()
    return bool(uid) and uid in load_banned_uids()


def load_tasks_config():
    default = {'routes': dict(DEFAULT_TASK_ROUTES), 'licenses': {}}
    if _supabase_enabled():
        remote = _supabase_get_state('tasks_config', None)
        if isinstance(remote, dict):
            return {
                'routes': dict(remote.get('routes') or DEFAULT_TASK_ROUTES),
                'licenses': dict(remote.get('licenses') or {})
            }
    try:
        data = json.loads(TASKS_CONFIG_FILE.read_text(encoding='utf-8'))
        return {
            'routes': dict((data or {}).get('routes') or DEFAULT_TASK_ROUTES),
            'licenses': dict((data or {}).get('licenses') or {})
        }
    except Exception:
        return default


def save_tasks_config(data):
    payload = {
        'routes': dict((data or {}).get('routes') or DEFAULT_TASK_ROUTES),
        'licenses': dict((data or {}).get('licenses') or {})
    }
    if _supabase_enabled():
        _supabase_set_state('tasks_config', payload)
    TASKS_CONFIG_FILE.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')


def merge_task_routes(base_routes=None, override_routes=None):
    merged = dict(DEFAULT_TASK_ROUTES)
    if isinstance(base_routes, dict):
        for key, value in base_routes.items():
            value = str(value or '').strip()
            if value:
                merged[str(key)] = value
    if isinstance(override_routes, dict):
        for key, value in override_routes.items():
            value = str(value or '').strip()
            if value:
                merged[str(key)] = value
    return merged


def secure_equals(left, right):
    left = str(left or '')
    right = str(right or '')
    return bool(left) and bool(right) and hmac.compare_digest(left, right)


def _client_ip(req):
    forwarded = str(req.headers.get('X-Forwarded-For') or '').split(',')[0].strip()
    return forwarded or str(req.remote_addr or '').strip()


def _rate_limit_ok(scope, key, limit_per_min):
    now = datetime.now().timestamp()
    bucket_key = f'{scope}:{key}'
    entries = [ts for ts in request_buckets.get(bucket_key, []) if now - ts < 60]
    if len(entries) >= max(1, int(limit_per_min or 1)):
        request_buckets[bucket_key] = entries
        return False
    entries.append(now)
    request_buckets[bucket_key] = entries
    return True


@app.before_request
def harden_request_gate():
    ip = _client_ip(request)
    path = str(request.path or '')
    if path.startswith('/admin/'):
        if not _rate_limit_ok('admin', ip, ADMIN_RATE_LIMIT_PER_MIN):
            return jsonify({'success': False, 'error': 'cok fazla istek'}), 429
    elif path.startswith('/api/python/') or path in {'/api/auth', '/api/heartbeat', '/api/client/command', '/api/debug-files/upload', '/api/telegram/register', '/api/telegram/screenshot', '/api/notice/next', '/api/notice/ack', '/api/tasks/analyze', '/api/tasks/config', '/api/bot/plan'}:
        if not _rate_limit_ok('api', ip, AUTH_RATE_LIMIT_PER_MIN):
            return jsonify({'success': False, 'error': 'cok fazla istek'}), 429
    return None


@app.after_request
def apply_security_headers(resp):
    resp.headers['X-Content-Type-Options'] = 'nosniff'
    resp.headers['X-Frame-Options'] = 'DENY'
    resp.headers['Referrer-Policy'] = 'no-referrer'
    resp.headers['Cache-Control'] = 'no-store'
    resp.headers['Pragma'] = 'no-cache'
    resp.headers['Permissions-Policy'] = 'geolocation=(), microphone=(), camera=()'
    return resp


def check_admin(req):
    token = str(req.headers.get('X-Admin-Token') or '').strip() or str(req.headers.get('Authorization') or '').replace('Bearer ', '').strip() or str(req.args.get('token') or '').strip()
    if not (bool(ADMIN_TOKEN) and bool(token) and hmac.compare_digest(token, ADMIN_TOKEN)):
        return False
    if ADMIN_ALLOWED_IPS:
        return _client_ip(req) in ADMIN_ALLOWED_IPS
    return True


def encrypt_license_for_server(payload: dict):
    plaintext = json.dumps(payload, separators=(',', ':')).encode('utf-8')
    cipher = AES.new(LICENSE_SECRET, AES.MODE_CBC, IV)
    encrypted = cipher.encrypt(pad(plaintext, AES.block_size))
    return base64.urlsafe_b64encode(encrypted).decode('utf-8')


def decrypt_license_for_server(token: str):
    try:
        clean_token = normalize_license_token(token)
        raw = base64.urlsafe_b64decode(clean_token.encode('utf-8'))
        cipher = AES.new(LICENSE_SECRET, AES.MODE_CBC, IV)
        plaintext = unpad(cipher.decrypt(raw), AES.block_size).decode('utf-8')
        return json.loads(plaintext)
    except Exception:
        return None


def recover_license_payload_from_store(encrypted_license: str):
    token = normalize_license_token(encrypted_license)
    if not token:
        return None
    for license_id, row in load_licenses().items():
        stored = normalize_license_token((row or {}).get('encrypted_license'))
        if not stored or not hmac.compare_digest(stored, token):
            continue
        return {
            'license_id': str(license_id or '').strip(),
            'client_name': str((row or {}).get('client_name') or 'Kullanici').strip(),
            'client_id': str((row or {}).get('client_id') or '').strip(),
            'script_hash': str((row or {}).get('script_hash') or '').strip()
        }
    return None


def build_session_token(license_id, uid):
    raw = f"{license_id}|{uid}|{datetime.now().isoformat()}|{secrets.token_hex(16)}"
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()


def derive_runtime_uid(license_id, client_id, fallback_uid=''):
    raw_uid = str(fallback_uid or '').strip().lower()
    if raw_uid:
        return raw_uid
    seed = f"{license_id}|{client_id}|guest"
    return 'guest_' + hashlib.sha256(seed.encode('utf-8')).hexdigest()[:24]


def identity_label_text(identity):
    text = str(identity or '').strip()
    return text or 'guest'


def evp_bytes_to_key(password, salt, key_len, iv_len):
    d = d_i = b''
    while len(d) < key_len + iv_len:
        d_i = hashlib.md5(d_i + password + salt).digest()
        d += d_i
    return d[:key_len], d[key_len:key_len + iv_len]


def encrypt_with_uid(data, uid):
    plaintext = json.dumps(data, separators=(',', ':')) if isinstance(data, (dict, list)) else str(data)
    salt = os.urandom(8)
    password = str(uid or '').encode('utf-8')
    key, iv = evp_bytes_to_key(password, salt, 32, 16)
    pad_len = 16 - (len(plaintext) % 16)
    padded = plaintext.encode('utf-8') + bytes([pad_len] * pad_len)
    cipher = AES.new(key, AES.MODE_CBC, iv)
    ciphertext = cipher.encrypt(padded)
    encrypted = b'Salted__' + salt + ciphertext
    return base64.b64encode(encrypted).decode('utf-8')


def encrypt_bot_for_uid(bot_code, uid):
    key_bytes = (str(uid or '').encode('utf-8') * 128)
    src = str(bot_code or '').encode('utf-8')
    xored = bytes(b ^ key_bytes[i % len(key_bytes)] for i, b in enumerate(src))
    return base64.b64encode(xored).decode('utf-8')


def patch_bot_content(content: str):
    server_url = request.host_url.rstrip('/') if request else ''
    content = str(content or '')
    if '__SERVER_URL__' in content:
        content = content.replace('__SERVER_URL__', server_url)
    return content


def _looks_like_userscript(content):
    text = str(content or '').strip()
    return bool(text) and (('// ==UserScript==' in text and '@match' in text) or '(function()' in text or 'GM_xmlhttpRequest' in text)


def load_bot_content():
    try:
        content = BOT_FILE.read_text(encoding='utf-8', errors='ignore') if BOT_FILE.exists() else ''
        stored_content = load_json(BOT_FILE, content)
        if _looks_like_userscript(stored_content):
            return str(stored_content)
        return content if _looks_like_userscript(content) else ''
    except Exception:
        return ''


def save_bot_content(content):
    normalized = str(content or '')
    save_json(BOT_FILE, normalized)
    BOT_FILE.write_text(normalized, encoding='utf-8')


def load_debug_files():
    data = load_json(DEBUG_FILES_FILE, {})
    return data if isinstance(data, dict) else {}


def save_debug_files(data):
    save_json(DEBUG_FILES_FILE, data if isinstance(data, dict) else {})


DEBUG_PACKAGE_HISTORY_LIMIT = 20


def make_debug_package(license_id, uid, request_id, files, package_type='manual', reason=''):
    now = datetime.now().isoformat()
    return {
        'package_id': secrets.token_hex(8),
        'license_id': str(license_id or '').strip(),
        'uid': str(uid or '').strip(),
        'created_at': now,
        'updated_at': now,
        'request_id': str(request_id or '').strip(),
        'package_type': str(package_type or 'manual').strip() or 'manual',
        'reason': str(reason or '').strip()[:500],
        'files': files if isinstance(files, dict) else {},
    }


def normalize_debug_entry(license_id, data):
    data = data if isinstance(data, dict) else {}
    history = data.get('history')
    if isinstance(history, list):
        packages = [item for item in history if isinstance(item, dict) and isinstance(item.get('files'), dict)]
    else:
        packages = []
    if isinstance(data.get('files'), dict) and data.get('files'):
        current_id = str(data.get('package_id') or data.get('request_id') or '').strip()
        already = any(str(pkg.get('package_id') or '') == current_id and current_id for pkg in packages)
        if not already:
            packages.append({
                'package_id': current_id or secrets.token_hex(8),
                'license_id': str(data.get('license_id') or license_id or '').strip(),
                'uid': str(data.get('uid') or '').strip(),
                'created_at': data.get('created_at') or data.get('updated_at') or '',
                'updated_at': data.get('updated_at') or data.get('created_at') or '',
                'request_id': str(data.get('request_id') or '').strip(),
                'package_type': str(data.get('package_type') or 'manual').strip() or 'manual',
                'reason': str(data.get('reason') or '').strip(),
                'files': data.get('files') or {},
            })
    packages.sort(key=lambda pkg: str(pkg.get('updated_at') or pkg.get('created_at') or ''), reverse=True)
    packages = packages[:DEBUG_PACKAGE_HISTORY_LIMIT]
    latest = packages[0] if packages else {}
    return {
        'license_id': str(data.get('license_id') or license_id or '').strip(),
        'uid': str(latest.get('uid') or data.get('uid') or '').strip(),
        'created_at': latest.get('created_at') or data.get('created_at') or '',
        'updated_at': latest.get('updated_at') or data.get('updated_at') or '',
        'request_id': latest.get('request_id') or data.get('request_id') or '',
        'package_id': latest.get('package_id') or data.get('package_id') or '',
        'package_type': latest.get('package_type') or data.get('package_type') or '',
        'reason': latest.get('reason') or data.get('reason') or '',
        'files': latest.get('files') or data.get('files') or {},
        'history': packages,
        'requested_at': data.get('requested_at') or '',
    }


def get_debug_package(data, package_id=''):
    normalized = normalize_debug_entry(data.get('license_id') if isinstance(data, dict) else '', data)
    package_id = str(package_id or '').strip()
    history = normalized.get('history') or []
    if package_id:
        for package in history:
            if str(package.get('package_id') or '') == package_id:
                return package
        return {}
    return history[0] if history else {}


def _cleanup_sessions(user):
    user = dict(user or {})
    sessions = []
    now = datetime.now()
    for session in (user.get('sessions') or []):
        session = dict(session or {})
        try:
            session_time = datetime.fromisoformat(str(session.get('time') or ''))
            if (now - session_time).total_seconds() <= SESSION_TTL_SECONDS:
                sessions.append(session)
        except Exception:
            continue
    user['sessions'] = sessions[-MAX_SESSIONS_PER_USER:]
    return user


def get_session_entry(user, token):
    token = str(token or '').strip()
    if not token or not isinstance(user, dict):
        return None
    user = _cleanup_sessions(user)
    for session in (user.get('sessions') or []):
        if secure_equals(str((session or {}).get('token') or '').strip(), token):
            return session
    return None


def valid_session(user, token):
    return get_session_entry(user, token) is not None


def resolve_session_license(user, token):
    session = get_session_entry(user, token)
    license_id = str((session or {}).get('license_id') or user.get('active_license_id') or user.get('license_id') or '').strip()
    return license_id, session


def is_license_online(row):
    hb = str((row or {}).get('last_heartbeat') or '').strip()
    if not hb:
        return False
    try:
        return (datetime.now() - datetime.fromisoformat(hb)).total_seconds() <= 45
    except Exception:
        return False


def pop_client_command_for_license(license_id, uid='', users=None):
    license_id = str(license_id or '').strip()
    uid = str(uid or '').strip().lower()
    user_rows = users if isinstance(users, dict) else load_users()
    user = dict(user_rows.get(uid) or {}) if uid else {}
    persisted = list(user.get('pending_client_commands') or [])
    if persisted:
        command = persisted.pop(0)
        user['pending_client_commands'] = persisted[-20:]
        user_rows[uid] = user
        save_users(user_rows)
        return command
    for index, command in enumerate(pending_client_commands):
        cmd_license_id = str((command or {}).get('license_id') or '').strip()
        if not cmd_license_id or cmd_license_id == license_id:
            return pending_client_commands.pop(index)
    return None


def queue_client_command(command, license_id=''):
    entry = {
        'command': str(command or '').strip(),
        'license_id': str(license_id or '').strip(),
        'time': datetime.now().isoformat(),
        'source': 'admin'
    }
    license_id = entry['license_id']
    if license_id:
        users = load_users()
        for uid, raw_user in users.items():
            user = dict(raw_user or {})
            active_license = str(user.get('active_license_id') or user.get('license_id') or '').strip()
            if active_license != license_id:
                continue
            commands = list(user.get('pending_client_commands') or [])
            commands.append(entry)
            user['pending_client_commands'] = commands[-20:]
            users[uid] = user
            save_users(users)
            return
    pending_client_commands.append(entry)


def queue_bot_command(command, license_id='', uid=''):
    pending_bot_commands.append({
        'command': str(command or '').strip().lower(),
        'license_id': str(license_id or '').strip(),
        'uid': str(uid or '').strip().lower(),
        'time': datetime.now().isoformat(),
        'source': 'telegram'
    })


def pop_bot_command(license_id='', uid=''):
    license_id = str(license_id or '').strip()
    uid = str(uid or '').strip().lower()
    for index, command in enumerate(pending_bot_commands):
        cmd_license_id = str((command or {}).get('license_id') or '').strip()
        cmd_uid = str((command or {}).get('uid') or '').strip().lower()
        if (license_id and cmd_license_id == license_id) or (uid and cmd_uid == uid) or (not cmd_license_id and not cmd_uid):
            return pending_bot_commands.pop(index)
    return None


def telegram_lang(license_row):
    lang = str((license_row or {}).get('language') or 'tr').strip().lower()
    return lang if lang in BOT_TELEGRAM_I18N else 'tr'


def tg_text(license_row, key, **kwargs):
    lang = telegram_lang(license_row)
    text = BOT_TELEGRAM_I18N.get(lang, BOT_TELEGRAM_I18N['tr']).get(key) or BOT_TELEGRAM_I18N['tr'].get(key) or key
    try:
        return str(text).format(**kwargs)
    except Exception:
        return str(text)


def build_license_telegram_menu(license_row=None):
    return {
        'keyboard': [
            [tg_text(license_row, 'status_button')],
            [tg_text(license_row, 'start_button'), tg_text(license_row, 'stop_button')],
            [tg_text(license_row, 'screenshot_button'), tg_text(license_row, 'refresh_button')],
        ],
        'resize_keyboard': True,
        'one_time_keyboard': False,
        'is_persistent': True
    }


def send_telegram_api(token, method, payload):
    token = str(token or '').strip()
    if not token:
        return False, {'error': 'telegram token bos'}
    try:
        body = json.dumps(payload or {}).encode('utf-8')
        req = urlrequest.Request(
            f'https://api.telegram.org/bot{token}/{method}',
            data=body,
            headers={'Content-Type': 'application/json'},
            method='POST'
        )
        with urlrequest.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode('utf-8'))
        return bool(data.get('ok')), data
    except (HTTPError, URLError) as e:
        return False, {'error': str(e)}
    except Exception as e:
        return False, {'error': str(e)}


def send_license_telegram_menu(license_row, text=None):
    token = str(license_row.get('telegram_token') or '').strip()
    chat_id = str(license_row.get('telegram_chat_id') or '').strip()
    if not token or not chat_id:
        return False, {'error': 'telegram bilgisi eksik'}
    return send_telegram_api(token, 'sendMessage', {
        'chat_id': chat_id,
        'text': text or tg_text(license_row, 'menu_ready'),
        'reply_markup': build_license_telegram_menu(license_row)
    })


def send_captcha_telegram_menu(license_row, game_id=None):
    token = str(license_row.get('telegram_token') or '').strip()
    chat_id = str(license_row.get('telegram_chat_id') or '').strip()
    if not token or not chat_id:
        return False, {'error': 'telegram bilgisi eksik'}
    send_license_telegram_menu(license_row, tg_text(license_row, 'menu_hint'))
    text = tg_text(license_row, 'captcha_detected', game=game_id or '-')
    return send_telegram_api(token, 'sendMessage', {
        'chat_id': chat_id,
        'text': text,
        'reply_markup': {
            'inline_keyboard': [
                [{'text': tg_text(license_row, 'captcha_inline'), 'callback_data': 'captcha_solved'}]
            ]
        }
    })


def send_telegram_photo(token, chat_id, photo_bytes, caption=''):
    token = str(token or '').strip()
    chat_id = str(chat_id or '').strip()
    if not token or not chat_id:
        return False, {'error': 'telegram bilgisi eksik'}
    boundary = '----SunflowerBoundary' + secrets.token_hex(8)
    body = BytesIO()

    def _write_field(name, value):
        body.write(f'--{boundary}\r\n'.encode('utf-8'))
        body.write(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode('utf-8'))
        body.write(str(value).encode('utf-8'))
        body.write(b'\r\n')

    _write_field('chat_id', chat_id)
    if caption:
        _write_field('caption', caption)
    body.write(f'--{boundary}\r\n'.encode('utf-8'))
    body.write(b'Content-Disposition: form-data; name="photo"; filename="sunflower.jpg"\r\n')
    body.write(b'Content-Type: image/jpeg\r\n\r\n')
    body.write(photo_bytes)
    body.write(b'\r\n')
    body.write(f'--{boundary}--\r\n'.encode('utf-8'))

    try:
        req = urlrequest.Request(
            f'https://api.telegram.org/bot{token}/sendPhoto',
            data=body.getvalue(),
            headers={'Content-Type': f'multipart/form-data; boundary={boundary}'},
            method='POST'
        )
        with urlrequest.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode('utf-8'))
        return bool(data.get('ok')), data
    except (HTTPError, URLError) as e:
        return False, {'error': str(e)}
    except Exception as e:
        return False, {'error': str(e)}


def process_telegram_action(license_row, action):
    action = str(action or '').strip().lower()
    license_id = str(license_row.get('license_id') or '').strip()
    uid = str(license_row.get('uid') or '').strip().lower()
    if action in {'status', 'bot_status'}:
        return send_license_telegram_menu(license_row, tg_text(license_row, 'status_text', ready=last_bot_status.get('ready_games_count', 0), played=last_bot_status.get('total_played_games', 0), power=last_bot_status.get('total_power', 0)))
    if action in {'start', 'captcha_solved'}:
        queue_bot_command('start', license_id, uid)
        msg = tg_text(license_row, 'captcha_solved') if action == 'captcha_solved' else tg_text(license_row, 'start_sent')
        return send_license_telegram_menu(license_row, msg)
    if action == 'stop':
        queue_bot_command('stop', license_id, uid)
        return send_license_telegram_menu(license_row, tg_text(license_row, 'stop_sent'))
    if action == 'refresh':
        queue_client_command('refresh_page', license_id)
        return send_license_telegram_menu(license_row, tg_text(license_row, 'refresh_sent'))
    if action == 'screenshot':
        queue_client_command('send_screenshot', license_id)
        return send_license_telegram_menu(license_row, tg_text(license_row, 'screenshot_sent'))
    return send_license_telegram_menu(license_row)


def poll_all_telegram_bots():
    tg_offsets = {}
    while True:
        try:
            licenses = load_licenses()
            for lid, row in licenses.items():
                token = str((row or {}).get('telegram_token') or '').strip()
                chat_id = str((row or {}).get('telegram_chat_id') or '').strip()
                if not token or not chat_id:
                    continue
                key = token[-24:]
                offset = int(tg_offsets.get(key, 0) or 0)
                ok, data = send_telegram_api(token, 'getUpdates', {'offset': offset, 'timeout': 0, 'allowed_updates': ['message', 'callback_query']})
                if not ok:
                    continue
                for upd in data.get('result', []):
                    update_id = int(upd.get('update_id', 0) or 0)
                    if update_id >= offset:
                        tg_offsets[key] = update_id + 1
                    callback = upd.get('callback_query') or {}
                    if callback:
                        incoming_chat = str((((callback.get('message') or {}).get('chat') or {}).get('id')) or '').strip()
                        if incoming_chat == chat_id:
                            action = str(callback.get('data') or '').strip().lower()
                            if action:
                                process_telegram_action(row, action)
                            callback_id = str(callback.get('id') or '').strip()
                            if callback_id:
                                send_telegram_api(token, 'answerCallbackQuery', {'callback_query_id': callback_id, 'text': tg_text(row, 'callback_ok')})
                        continue
                    msg = upd.get('message') or {}
                    incoming_chat = str(((msg.get('chat') or {}).get('id')) or '').strip()
                    if incoming_chat != chat_id:
                        continue
                    text = str(msg.get('text') or '').strip().lower()
                    if text in {'/start', '/menu', 'menu', '🎮 bot durumu', '🎮 bot status'}:
                        process_telegram_action(row, 'status' if 'durum' in text or 'status' in text else 'menu')
                    elif text in {'▶️ başlat', '▶️ baslat', '▶️ start'}:
                        process_telegram_action(row, 'start')
                    elif text in {'✅ cozdum devam et', '✅ çözdüm devam et', 'cozdum devam et', 'çözdüm devam et', '✅ cozdum', '✅ çözdüm', '✅ solved', 'solved'}:
                        process_telegram_action(row, 'captcha_solved')
                    elif text in {'⏹️ durdur', '⏹️ stop'}:
                        process_telegram_action(row, 'stop')
                    elif text in {'📸 ekran al', '📸 screenshot'}:
                        process_telegram_action(row, 'screenshot')
                    elif text in {'🔄 sayfa yenile', '🔄 refresh page'}:
                        process_telegram_action(row, 'refresh')
        except Exception as e:
            log_event(f'Telegram polling error: {e}')
        threading.Event().wait(5)


def is_revoked_license(license_id='', encrypted_license='', client_id='', script_hash=''):
    encrypted_license = normalize_license_token(encrypted_license)
    for item in load_revoked_licenses():
        if license_id and str(item.get('license_id') or '').strip() == str(license_id).strip():
            return True
        if encrypted_license and normalize_license_token(item.get('encrypted_license')) == encrypted_license:
            return True
        if client_id and str(item.get('client_id') or '').strip() == str(client_id).strip():
            return True
        if script_hash and str(item.get('script_hash') or '').strip() == str(script_hash).strip():
            return True
    return False


def require_bot_identity(req):
    uid = str(req.headers.get('X-VIP-UID') or '').strip().lower()
    session_token = str(req.headers.get('X-VIP-Session-Token') or '').strip()
    client_id = str(req.headers.get('X-VIP-Client-ID') or '').strip()
    script_hash = str(req.headers.get('X-VIP-Script-Hash') or '').strip()
    if not uid or not session_token or not client_id:
        return None, (jsonify({'success': False, 'error': 'yetkisiz bot'}), 401)
    if is_banned_uid(uid):
        return None, (jsonify({'success': False, 'error': 'Script gecersiz Hata kodu (4003)'}), 403)
    users = load_users()
    user = users.get(uid)
    if not user or not valid_session(user, session_token):
        return None, (jsonify({'success': False, 'error': 'yetkisiz bot'}), 401)
    license_id, session = resolve_session_license(user, session_token)
    licenses = load_licenses()
    row = dict(licenses.get(license_id or '', {}))
    if not row or not row.get('active', True) or str(row.get('status') or 'active').strip().lower() != 'active':
        return None, (jsonify({'success': False, 'error': 'off'}), 403)
    if str(row.get('uid') or '').strip().lower() != uid:
        return None, (jsonify({'success': False, 'error': 'script gecersiz'}), 403)
    expected_client_id = str((session or {}).get('client_id') or row.get('client_id') or '').strip()
    if expected_client_id and client_id != expected_client_id:
        return None, (jsonify({'success': False, 'error': 'script kimligi uyusmuyor'}), 401)
    expected_hash = str((session or {}).get('script_hash') or row.get('script_hash') or '').strip()
    if expected_hash and script_hash and script_hash != expected_hash:
        return None, (jsonify({'success': False, 'error': 'script dogrulamasi basarisiz'}), 401)
    return {'uid': uid, 'license_id': license_id, 'user': user, 'license': row, 'session': session}, None


@app.get('/')
def index():
    return jsonify({'success': True, 'service': 'sunflower-server', 'status': 'ok'})


@app.get('/health')
def health():
    return jsonify({'success': True, 'service': 'sunflower-server', 'time': datetime.now().isoformat()})


@app.get('/api/health')
def api_health():
    return jsonify({'success': True, 'service': 'sunflower-server', 'time': datetime.now().isoformat()})


@app.get('/api/config-status')
def api_config_status():
    token_text = str(ADMIN_TOKEN or '')
    d1_host = urlparse(_normalized_d1_state_url()).netloc if D1_STATE_API_URL else ''
    return jsonify({
        'success': True,
        'admin_token_set': bool(token_text),
        'admin_token_len': len(token_text),
        'admin_token_hash': hashlib.sha256(token_text.encode('utf-8')).hexdigest()[:12] if token_text else '',
        'cloudflare_d1_enabled': _cloudflare_d1_enabled(),
        'd1_enabled': _d1_state_enabled(),
        'd1_url_set': bool(D1_STATE_API_URL),
        'd1_host': d1_host,
        'supabase_enabled': _supabase_enabled(),
    })


@app.post('/admin/persistence-probe')
def admin_persistence_probe():
    if not check_admin(request):
        return jsonify({'success': False, 'error': 'yetkisiz'}), 401
    probe = {'nonce': secrets.token_hex(12), 'created_at': datetime.now().isoformat()}
    worker_saved = _d1_set_state('persistence_probe', probe)
    worker_value = _d1_get_state('persistence_probe', None) if worker_saved else None
    direct_saved = _cloudflare_d1_set_state('persistence_probe', probe)
    direct_value = _cloudflare_d1_get_state('persistence_probe', None) if direct_saved else None
    worker_verified = worker_saved and _state_equal(worker_value, probe)
    direct_verified = direct_saved and _state_equal(direct_value, probe)
    return jsonify({
        'success': bool(worker_verified or direct_verified),
        'worker_enabled': _d1_state_enabled(),
        'worker_verified': bool(worker_verified),
        'direct_enabled': _cloudflare_d1_enabled(),
        'direct_verified': bool(direct_verified),
        'd1_host': urlparse(_normalized_d1_state_url()).netloc if D1_STATE_API_URL else '',
    }), (200 if (worker_verified or direct_verified) else 503)


@app.get('/api/public-links')
def public_links():
    return jsonify({'success': True, 'quick_links': load_quick_links()})


@app.post('/api/auth')
def api_auth():
    data = request.get_json(silent=True) or {}
    uid = str(data.get('uid') or '').strip().lower()
    encrypted_license = normalize_license_token(data.get('license_key'))
    client_id = str(data.get('client_id') or '').strip()
    script_hash = str(data.get('script_hash') or '').strip()
    language = str(data.get('language') or 'tr').strip().lower() or 'tr'

    if not encrypted_license:
        return jsonify({'success': False, 'error': 'Lisans gerekli'}), 400
    if is_banned_uid(uid):
        return jsonify({'success': False, 'error': 'Script gecersiz Hata kodu (4003)'}), 403

    payload = decrypt_license_for_server(encrypted_license)
    if not payload:
        payload = recover_license_payload_from_store(encrypted_license)
    if not payload:
        return jsonify({'success': False, 'error': 'Gecersiz lisans'}), 403

    license_id = str(payload.get('license_id') or '').strip()
    if not license_id:
        return jsonify({'success': False, 'error': 'Lisans bozuk'}), 403
    if is_revoked_license(license_id, encrypted_license, client_id, script_hash):
        return jsonify({'success': False, 'error': 'Script gecersiz'}), 403

    uid = derive_runtime_uid(license_id, client_id, uid)
    if is_banned_uid(uid):
        return jsonify({'success': False, 'error': 'Script gecersiz Hata kodu (4003)'}), 403

    licenses = load_licenses()
    row = dict(licenses.get(license_id, {}))
    if not row:
        row = {
            'license_id': license_id,
            'client_name': str(payload.get('client_name') or 'Kullanici').strip(),
            'client_id': str(payload.get('client_id') or client_id).strip(),
            'encrypted_license': encrypted_license,
            'script_hash': str(payload.get('script_hash') or script_hash).strip(),
            'uid': '',
            'status': 'active',
            'active': True,
            'uid_mode': 'replace',
            'language': language,
            'created_at': datetime.now().isoformat(),
            'last_heartbeat': '',
            'telegram_token': '',
            'telegram_chat_id': '',
            'sessions': []
        }

    if not row.get('active', True) or str(row.get('status') or 'active').strip().lower() != 'active':
        return jsonify({'success': False, 'error': 'Lisans pasif'}), 403

    stored_client_id = str(row.get('client_id') or '').strip()
    if stored_client_id and client_id and stored_client_id != client_id:
        return jsonify({'success': False, 'error': 'Script gecersiz'}), 403

    stored_hash = str(row.get('script_hash') or '').strip()
    if stored_hash and script_hash and stored_hash != script_hash:
        return jsonify({'success': False, 'error': 'Script gecersiz'}), 403

    allow_uid_change = bool(row.get('allow_uid_change', str(row.get('uid_mode') or 'replace') != 'fixed'))
    current_uid = str(row.get('uid') or '').strip().lower()
    if current_uid and current_uid != uid and not allow_uid_change:
        return jsonify({'success': False, 'error': 'Script gecersiz'}), 403

    users = load_users()
    if current_uid and current_uid != uid and allow_uid_change:
        users.pop(current_uid, None)
    for other_lid, other_row in list(licenses.items()):
        if str(other_lid or '').strip() == license_id:
            continue
        other_row = dict(other_row or {})
        other_uid = str(other_row.get('uid') or '').strip().lower()
        if other_uid == uid:
            other_row['last_uid'] = other_uid
            other_row['uid'] = ''
            other_row['last_heartbeat'] = ''
            other_row['sessions'] = []
            if str(other_row.get('status') or '').strip().lower() == 'banned':
                other_row['active'] = False
            else:
                other_row['active'] = True
                other_row['status'] = 'active'
            licenses[other_lid] = other_row
    session_token = build_session_token(license_id, uid)

    user = _cleanup_sessions(dict(users.get(uid) or {}))
    user.setdefault('uid', uid)
    user.setdefault('name', str(row.get('client_name') or 'Kullanici'))
    user.setdefault('created', datetime.now().isoformat())
    user.setdefault('sessions', [])
    user.setdefault('seen_notice_ids', [])
    user.setdefault('delivered_notice_ids', [])
    user.setdefault('seen_personal_notice_ids', [])
    user.setdefault('delivered_personal_notice_ids', [])
    user['last_login'] = datetime.now().isoformat()
    user['license_id'] = license_id
    user['active_license_id'] = license_id
    user['language'] = language
    user['sessions'].append({
        'token': session_token,
        'license_id': license_id,
        'client_id': client_id,
        'script_hash': script_hash,
        'time': datetime.now().isoformat()
    })
    user['sessions'] = user['sessions'][-MAX_SESSIONS_PER_USER:]
    users[uid] = user
    save_users(users)

    row['uid'] = uid
    row['last_login'] = datetime.now().isoformat()
    row['last_heartbeat'] = datetime.now().isoformat()
    row['client_id'] = stored_client_id or client_id or ''
    row['script_hash'] = stored_hash or script_hash or ''
    row['language'] = language
    row['active'] = True
    row['status'] = 'active'
    row['sessions'] = [s for s in (row.get('sessions') or []) if isinstance(s, dict) and str((s or {}).get('time') or '').strip()]
    row.setdefault('sessions', [])
    row['sessions'].append({'token': session_token, 'uid': uid, 'time': datetime.now().isoformat()})
    row['sessions'] = row['sessions'][-MAX_SESSIONS_PER_USER:]
    licenses[license_id] = row
    save_licenses(licenses)

    patched_bot = patch_bot_content(load_bot_content())
    if not str(patched_bot or '').strip():
        return jsonify({'success': False, 'error': 'Bot bulunamadi'}), 503
    patched_bot = patched_bot.replace('__VIP_SCRIPT_CLIENT_ID__', stored_client_id or client_id or '')
    patched_bot = patched_bot.replace('__VIP_SCRIPT_HASH__', stored_hash or script_hash or '')
    patched_bot = patched_bot.replace('__VIP_SCRIPT_SESSION__', session_token)
    patched_bot = patched_bot.replace('__VIP_SCRIPT_UID__', uid)

    return jsonify({
        'success': True,
        'session_token': session_token,
        'license_id': license_id,
        'uid': uid,
        'identity': identity_label_text(uid),
        'language': row.get('language', 'tr'),
        'quick_links': load_quick_links(),
        'bot_code': encrypt_bot_for_uid(patched_bot, uid)
    })


@app.post('/api/heartbeat')
def api_heartbeat():
    data = request.get_json(silent=True) or {}
    uid = str(data.get('uid') or '').strip().lower()
    token = str(data.get('token') or '').strip()
    incoming_client_id = str(data.get('client_id') or '').strip()
    incoming_hash = str(data.get('script_hash') or '').strip()
    if not token or not uid:
        return jsonify({'success': False, 'error': 'Eksik heartbeat'}), 400
    if is_banned_uid(uid):
        return jsonify({'success': False, 'error': 'Script gecersiz Hata kodu (4003)'}), 403
    users = load_users()
    licenses = load_licenses()
    user = users.get(uid)
    if not user or not valid_session(user, token):
        return jsonify({'success': False, 'error': 'Oturum yok'}), 403
    license_id, session = resolve_session_license(user, token)
    row = dict(licenses.get(license_id, {}))
    if not row or not row.get('active', True) or str(row.get('status') or 'active').lower() != 'active':
        return jsonify({'success': False, 'error': 'off'}), 403
    if str(row.get('uid') or '').strip().lower() != uid:
        return jsonify({'success': False, 'error': 'invalid uid'}), 403
    expected_client_id = str((session or {}).get('client_id') or row.get('client_id') or '').strip()
    if expected_client_id and incoming_client_id and incoming_client_id != expected_client_id:
        return jsonify({'success': False, 'error': 'off'}), 403
    expected_hash = str((session or {}).get('script_hash') or row.get('script_hash') or '').strip()
    if expected_hash and incoming_hash and incoming_hash != expected_hash:
        return jsonify({'success': False, 'error': 'off'}), 403
    now_iso = datetime.now().isoformat()
    row['last_heartbeat'] = now_iso
    row['last_page'] = str(data.get('page') or '')
    licenses[license_id] = row
    save_licenses(licenses)
    user['last_heartbeat'] = now_iso
    user['active_license_id'] = license_id
    users[uid] = user
    save_users(users)
    return jsonify({'success': True})


@app.post('/api/bot/current')
def api_bot_current():
    data = request.get_json(silent=True) or {}
    uid = str(data.get('uid') or '').strip().lower()
    token = str(data.get('token') or '').strip()
    if not token or not uid:
        return jsonify({'success': False, 'error': 'Eksik oturum'}), 400
    if is_banned_uid(uid):
        return jsonify({'success': False, 'error': 'Script gecersiz Hata kodu (4003)'}), 403
    users = load_users()
    licenses = load_licenses()
    user = users.get(uid)
    if not user or not valid_session(user, token):
        return jsonify({'success': False, 'error': 'Oturum yok'}), 403
    license_id, session = resolve_session_license(user, token)
    row = dict(licenses.get(license_id, {}))
    if not row or not row.get('active', True) or str(row.get('status') or 'active').lower() != 'active':
        return jsonify({'success': False, 'error': 'off'}), 403
    if str(row.get('uid') or '').strip().lower() != uid:
        return jsonify({'success': False, 'error': 'invalid uid'}), 403

    patched_bot = patch_bot_content(load_bot_content())
    if not str(patched_bot or '').strip():
        return jsonify({'success': False, 'error': 'Bot bulunamadi'}), 503
    patched_bot = patched_bot.replace('__VIP_SCRIPT_CLIENT_ID__', str((session or {}).get('client_id') or row.get('client_id') or ''))
    patched_bot = patched_bot.replace('__VIP_SCRIPT_HASH__', str((session or {}).get('script_hash') or row.get('script_hash') or ''))
    patched_bot = patched_bot.replace('__VIP_SCRIPT_SESSION__', token)
    patched_bot = patched_bot.replace('__VIP_SCRIPT_UID__', uid)

    return jsonify({
        'success': True,
        'license_id': license_id,
        'uid': uid,
        'bot_code': encrypt_bot_for_uid(patched_bot, uid)
    })


@app.post('/api/client/command')
def api_client_command():
    data = request.get_json(silent=True) or {}
    uid = str(data.get('uid') or '').strip().lower()
    token = str(data.get('token') or '').strip()
    if is_banned_uid(uid):
        return jsonify({'success': False, 'error': 'Script gecersiz Hata kodu (4003)'}), 403
    users = load_users()
    user = users.get(uid)
    if not user or not valid_session(user, token):
        return jsonify({'success': False, 'error': 'Oturum yok'}), 403
    license_id, _ = resolve_session_license(user, token)
    return jsonify({'success': True, 'command': pop_client_command_for_license(license_id, uid, users)})


@app.post('/api/debug-files/upload')
def api_debug_files_upload():
    data = request.get_json(silent=True) or {}
    uid = str(data.get('uid') or '').strip().lower()
    token = str(data.get('token') or '').strip()
    files = data.get('files') or {}
    if not token or not uid:
        return jsonify({'success': False, 'error': 'Eksik oturum'}), 400
    if not isinstance(files, dict):
        return jsonify({'success': False, 'error': 'Dosya yok'}), 400
    if is_banned_uid(uid):
        return jsonify({'success': False, 'error': 'Script gecersiz Hata kodu (4003)'}), 403
    users = load_users()
    user = users.get(uid)
    if not user or not valid_session(user, token):
        return jsonify({'success': False, 'error': 'Oturum yok'}), 403
    license_id, _ = resolve_session_license(user, token)
    licenses = load_licenses()
    row = dict(licenses.get(license_id, {}))
    if not row or not row.get('active', True) or str(row.get('status') or 'active').lower() != 'active':
        return jsonify({'success': False, 'error': 'off'}), 403

    clean_files = {}
    for raw_name, value in files.items():
        name = str(raw_name or '').strip().replace('\\', '_').replace('/', '_')
        if not name or not (name.endswith('.txt') or name.endswith('.json')):
            continue
        clean_files[name[:80]] = str(value or '')[:15_000_000]
    if not clean_files:
        return jsonify({'success': False, 'error': 'Dosya yok'}), 400
    request_id = str(data.get('request_id') or '').strip()
    raw_package_type = str(data.get('package_type') or '').strip().lower()
    allowed_package_types = {'manual', 'eye', 'auto', 'error', 'motor', 'refresh', 'template'}
    if raw_package_type in allowed_package_types:
        package_type = raw_package_type
    else:
        package_type = 'eye' if request_id.startswith('eye_') or any(str(name).startswith('goz_') for name in clean_files.keys()) else 'manual'
    reason = str(data.get('reason') or '').strip()[:500]
    package = make_debug_package(license_id, uid, request_id, clean_files, package_type, reason)
    debug_files = load_debug_files()
    entry = normalize_debug_entry(license_id, debug_files.get(license_id) or {})
    history = entry.get('history') or []
    history.insert(0, package)
    history = history[:DEBUG_PACKAGE_HISTORY_LIMIT]
    entry.update({
        'license_id': license_id,
        'uid': uid,
        'updated_at': package['updated_at'],
        'request_id': package['request_id'],
        'package_id': package['package_id'],
        'package_type': package['package_type'],
        'reason': package.get('reason') or '',
        'files': clean_files,
        'history': history,
    })
    debug_files[license_id] = entry
    save_debug_files(debug_files)
    return jsonify({
        'success': True,
        'license_id': license_id,
        'package_id': package['package_id'],
        'package_type': package['package_type'],
        'updated_at': package['updated_at']
    })


@app.post('/api/telegram/register')
def api_telegram_register():
    data = request.get_json(silent=True) or {}
    uid = str(data.get('uid') or '').strip().lower()
    token = str(data.get('token') or '').strip()
    tg_token = str(data.get('telegram_token') or '').strip()
    tg_chat_id = str(data.get('telegram_chat_id') or '').strip()
    if is_banned_uid(uid):
        return jsonify({'success': False, 'error': 'Script gecersiz Hata kodu (4003)'}), 403
    users = load_users()
    licenses = load_licenses()
    user = users.get(uid)
    if not user or not valid_session(user, token):
        return jsonify({'success': False, 'error': 'Oturum yok'}), 403
    license_id, _ = resolve_session_license(user, token)
    row = dict(licenses.get(license_id, {}))
    if tg_token and tg_chat_id:
        ok, resp = send_telegram_api(tg_token, 'getMe', {})
        if not ok:
            return jsonify({'success': False, 'error': 'Telegram bot token gecersiz', 'detail': resp}), 400
    old_token = str(row.get('telegram_token') or '').strip()
    old_chat_id = str(row.get('telegram_chat_id') or '').strip()
    row['telegram_token'] = tg_token
    row['telegram_chat_id'] = tg_chat_id
    row['telegram_connected_at'] = datetime.now().isoformat()
    licenses[license_id] = row
    save_licenses(licenses)
    if tg_token and tg_chat_id and (tg_token != old_token or tg_chat_id != old_chat_id):
        send_license_telegram_menu(row, tg_text(row, 'telegram_connected'))
    return jsonify({'success': True})


@app.post('/api/telegram/screenshot')
def api_telegram_screenshot():
    data = request.get_json(silent=True) or {}
    uid = str(data.get('uid') or '').strip().lower()
    token = str(data.get('token') or '').strip()
    image = str(data.get('image') or '')
    if is_banned_uid(uid):
        return jsonify({'success': False, 'error': 'Script gecersiz Hata kodu (4003)'}), 403
    users = load_users()
    licenses = load_licenses()
    user = users.get(uid)
    if not user or not valid_session(user, token):
        return jsonify({'success': False, 'error': 'Oturum yok'}), 403
    license_id, _ = resolve_session_license(user, token)
    row = dict(licenses.get(license_id, {}))
    if ',' in image:
        image = image.split(',', 1)[1]
    try:
        photo_bytes = base64.b64decode(image)
    except Exception:
        return jsonify({'success': False, 'error': 'Goruntu bozuk'}), 400
    ok, resp = send_telegram_photo(str(row.get('telegram_token') or ''), str(row.get('telegram_chat_id') or ''), photo_bytes, tg_text(row, 'screenshot_caption'))
    if not ok:
        return jsonify({'success': False, 'error': 'Telegrama gonderilemedi', 'detail': resp}), 400
    return jsonify({'success': True})


@app.post('/encrypt')
def compat_encrypt():
    try:
        data = request.get_json(silent=True) or {}
        uid = str(data.get('uid') or data.get('user_id') or '').strip()
        if not uid:
            return jsonify({'success': False, 'error': 'uid gerekli'}), 400
        user_game_id = str(data.get('user_game_id') or '').strip()
        if not user_game_id:
            return jsonify({'success': False, 'error': 'user_game_id gerekli'}), 400
        payload = {
            'userGameId': int(user_game_id),
            'power': int(data.get('power') or 0),
            'winStatus': data.get('win_status', 3),
            'captchaToken': '',
            'operatingSystem': 'Windows',
            'possibleScriptedMovements': 0,
        }
        encrypted = encrypt_with_uid(payload, uid)
        return jsonify({'success': True, 'encrypted': encrypted, 'user_id': uid})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@app.post('/api/tasks/config')
def api_tasks_config():
    bot_auth, error = require_bot_identity(request)
    if error:
        return error
    tasks_config = load_tasks_config()
    license_id = bot_auth['license_id']
    row = dict((bot_auth.get('license') or {}))
    license_routes = dict(row.get('task_routes') or (tasks_config.get('licenses') or {}).get(license_id) or {})
    route_profile = merge_task_routes(tasks_config.get('routes') or {}, license_routes)
    return jsonify({
        'success': True,
        'uid': bot_auth['uid'],
        'license_id': license_id,
        'routes': route_profile,
        'source': 'license' if license_routes else 'global'
    })


@app.post('/api/tasks/analyze')
def api_tasks_analyze():
    bot_auth, error = require_bot_identity(request)
    if error:
        return error
    data = request.get_json(silent=True) or {}
    return jsonify({'success': True, 'analysis': data})


@app.post('/api/bot/plan')
def api_bot_plan():
    bot_auth, error = require_bot_identity(request)
    if error:
        return error
    data = request.get_json(silent=True) or {}
    available_games = [int(x) for x in (data.get('available_games') or []) if str(x).isdigit()]
    selected_games = [int(x) for x in (data.get('selected_games') or []) if str(x).isdigit()]
    planned_wait_seconds = 3 + (secrets.randbelow(13) if available_games else 0)
    next_game_id = None
    if available_games:
        preferred = [gid for gid in selected_games if gid in available_games]
        pool = preferred or available_games
        next_game_id = pool[secrets.randbelow(len(pool))]
    return jsonify({'success': True, 'plan': {'next_game_id': next_game_id, 'wait_seconds': planned_wait_seconds, 'should_win': True, 'reason': 'server_plan'}})


@app.post('/api/notice/next')
def api_notice_next():
    data = request.get_json(silent=True) or {}
    uid = str(data.get('uid') or '').strip().lower()
    token = str(data.get('token') or '').strip()
    if is_banned_uid(uid):
        return jsonify({'success': False, 'error': 'Script gecersiz Hata kodu (4003)'}), 403
    users = load_users()
    licenses = load_licenses()
    user = users.get(uid)
    if not user or not valid_session(user, token):
        return jsonify({'success': False, 'error': 'Oturum yok'}), 403
    license_id, _ = resolve_session_license(user, token)
    row = dict(licenses.get(license_id, {}))
    personal = (row.get('personal_notice') or {})
    if personal.get('id') and personal.get('text') and personal['id'] not in (user.get('seen_personal_notice_ids') or []) and personal['id'] not in (user.get('delivered_personal_notice_ids') or []):
        user.setdefault('delivered_personal_notice_ids', []).append(personal['id'])
        users[uid] = user
        save_users(users)
        row['message_status'] = 'Gonderildi'
        row['message_text'] = str(personal.get('text') or '').strip()
        licenses[license_id] = row
        save_licenses(licenses)
        return jsonify({'success': True, 'notice': personal})
    notice = load_notice()
    if not notice.get('id') or not notice.get('text'):
        return jsonify({'success': True, 'notice': None})
    if notice['id'] in (user.get('seen_notice_ids') or []) or notice['id'] in (user.get('delivered_notice_ids') or []):
        return jsonify({'success': True, 'notice': None})
    user.setdefault('delivered_notice_ids', []).append(notice['id'])
    users[uid] = user
    save_users(users)
    row['message_status'] = 'Gonderildi'
    row['message_text'] = str(notice.get('text') or '').strip()
    licenses[license_id] = row
    save_licenses(licenses)
    return jsonify({'success': True, 'notice': notice})


@app.post('/api/notice/ack')
def api_notice_ack():
    data = request.get_json(silent=True) or {}
    uid = str(data.get('uid') or '').strip().lower()
    token = str(data.get('token') or '').strip()
    notice_id = str(data.get('notice_id') or '').strip()
    if is_banned_uid(uid):
        return jsonify({'success': False, 'error': 'Script gecersiz Hata kodu (4003)'}), 403
    users = load_users()
    licenses = load_licenses()
    user = users.get(uid)
    if not user or not valid_session(user, token):
        return jsonify({'success': False, 'error': 'Oturum yok'}), 403
    license_id, _ = resolve_session_license(user, token)
    row = dict(licenses.get(license_id, {}))
    if notice_id:
        personal = dict((row or {}).get('personal_notice') or {})
        current_notice = load_notice()
        is_personal = notice_id and notice_id == str(personal.get('id') or '').strip()
        is_global = notice_id and notice_id == str((current_notice or {}).get('id') or '').strip()
        user.setdefault('seen_notice_ids', [])
        user.setdefault('seen_personal_notice_ids', [])
        if is_global and notice_id not in user['seen_notice_ids']:
            user['seen_notice_ids'].append(notice_id)
        if is_personal and notice_id not in user['seen_personal_notice_ids']:
            user['seen_personal_notice_ids'].append(notice_id)
        users[uid] = user
        save_users(users)
        if row:
            row['message_status'] = 'Okundu'
            licenses[license_id] = row
            save_licenses(licenses)
    return jsonify({'success': True})


@app.get('/admin/licenses')
def admin_licenses():
    if not check_admin(request):
        return jsonify({'success': False, 'error': 'yetkisiz'}), 403
    licenses = load_licenses()
    users = load_users()
    result = {}
    for lid, row in licenses.items():
        row = dict(row or {})
        linked_user = {}
        for _, user_row in users.items():
            user_row = dict(user_row or {})
            if str(user_row.get('active_license_id') or user_row.get('license_id') or '').strip() == str(lid):
                linked_user = user_row
                break
        if linked_user:
            if linked_user.get('last_heartbeat'):
                row['last_heartbeat'] = linked_user.get('last_heartbeat')
            if linked_user.get('uid'):
                row['uid'] = linked_user.get('uid')
            if linked_user.get('language'):
                row['language'] = linked_user.get('language')
        row['runtime_online'] = is_license_online(row)
        row['display_uid'] = str(row.get('uid') or '').strip() if row['runtime_online'] else ''
        row['uid_hash'] = uid_hash_text(row.get('uid')) if row.get('uid') else ''
        row.pop('sessions', None)
        row['row_tag'] = 'online' if row['runtime_online'] else ('banned' if str(row.get('status') or '').strip().lower() == 'banned' else ('passive' if not row.get('active', True) else 'active'))
        row['status_text'] = 'Online' if row['runtime_online'] else ('Banned' if str(row.get('status') or '').strip().lower() == 'banned' else ('Off' if not row.get('active', True) else 'Bekliyor'))
        result[lid] = row
    return jsonify({'success': True, 'licenses': result})


@app.get('/admin/users')
def admin_users():
    if not check_admin(request):
        return jsonify({'success': False, 'error': 'yetkisiz'}), 403
    users = load_users()
    sanitized = {}
    for uid, row in users.items():
        row = dict(row or {})
        row.pop('sessions', None)
        sanitized[uid] = row
    return jsonify({'success': True, 'users': sanitized})


@app.post('/admin/license/create')
def admin_license_create():
    if not check_admin(request):
        return jsonify({'success': False, 'error': 'yetkisiz'}), 403
    data = request.get_json(silent=True) or {}
    license_id = 'SFL-' + secrets.token_hex(8).upper()
    payload = {
        'license_id': license_id,
        'client_name': str(data.get('client_name') or '').strip(),
        'client_id': str(data.get('client_id') or '').strip(),
        'script_hash': str(data.get('script_hash') or '').strip(),
        'issued_at': datetime.now().isoformat()
    }
    encrypted_license = encrypt_license_for_server(payload)
    licenses = load_licenses()
    row = {
        'license_id': license_id,
        'client_name': str(data.get('client_name') or '').strip(),
        'client_id': str(data.get('client_id') or '').strip(),
        'encrypted_license': encrypted_license,
        'script_hash': str(data.get('script_hash') or '').strip(),
        'script_file': str(data.get('script_file') or '').strip(),
        'uid': '',
        'active': str(data.get('status') or 'active').strip() == 'active',
        'status': str(data.get('status') or 'active').strip() or 'active',
        'uid_mode': str(data.get('uid_mode') or 'replace').strip() or 'replace',
        'allow_uid_change': str(data.get('uid_mode') or 'replace').strip() != 'fixed',
        'language': str(data.get('language') or 'tr').strip() or 'tr',
        'created_at': datetime.now().isoformat(),
        'last_heartbeat': '',
        'message_status': '',
        'message_text': '',
        'telegram_token': '',
        'telegram_chat_id': '',
        'sessions': []
    }
    licenses[license_id] = row
    save_licenses(licenses)
    return jsonify({'success': True, 'license_id': license_id, 'encrypted_license': encrypted_license, 'license': row})


@app.get('/admin/tasks/config')
def admin_tasks_config_get():
    if not check_admin(request):
        return jsonify({'success': False, 'error': 'yetkisiz'}), 403
    return jsonify({'success': True, 'config': load_tasks_config()})


@app.post('/admin/tasks/config')
def admin_tasks_config_set():
    if not check_admin(request):
        return jsonify({'success': False, 'error': 'yetkisiz'}), 403
    data = request.get_json(silent=True) or {}
    config = load_tasks_config()
    global_routes = dict(config.get('routes') or {})
    incoming_routes = dict(data.get('routes') or {})
    for key in ['games_page', 'preview_page', 'status_page', 'claim_pattern']:
        if key in incoming_routes:
            value = str(incoming_routes.get(key) or '').strip()
            if value:
                global_routes[key] = value
    license_id = str(data.get('license_id') or '').strip()
    if license_id:
        config.setdefault('licenses', {})
        config['licenses'][license_id] = merge_task_routes({}, dict(data.get('license_routes') or {}))
        licenses = load_licenses()
        row = dict(licenses.get(license_id, {}))
        if row:
            row['task_routes'] = dict(config['licenses'][license_id])
            licenses[license_id] = row
            save_licenses(licenses)
    config['routes'] = merge_task_routes(global_routes, {})
    save_tasks_config(config)
    return jsonify({'success': True, 'config': config})


@app.post('/admin/notice')
def admin_notice():
    if not check_admin(request):
        return jsonify({'success': False, 'error': 'yetkisiz'}), 403
    data = request.get_json(silent=True) or {}
    notice = {
        'id': str(data.get('id') or secrets.token_hex(8)),
        'text': str(data.get('text') or '').strip(),
        'created_at': str(data.get('created_at') or datetime.now().isoformat()),
        'links': dict(data.get('links') or {}),
        'links_active': bool(data.get('links_active', True))
    }
    save_notice(notice)
    licenses = load_licenses()
    for lid, row in list(licenses.items()):
        row = dict(row or {})
        row['message_status'] = 'Gonderildi'
        row['message_text'] = str(notice.get('text') or '').strip()
        licenses[lid] = row
    save_licenses(licenses)
    return jsonify({'success': True, 'notice': notice})


@app.post('/admin/notice/user')
def admin_notice_user():
    if not check_admin(request):
        return jsonify({'success': False, 'error': 'yetkisiz'}), 403
    data = request.get_json(silent=True) or {}
    license_id = str(data.get('license_id') or '').strip()
    text = str(data.get('text') or '').strip()
    if not license_id or not text:
        return jsonify({'success': False, 'error': 'eksik alan'}), 400
    licenses = load_licenses()
    row = dict(licenses.get(license_id, {}))
    if not row:
        return jsonify({'success': False, 'error': 'lisans yok'}), 404
    row['personal_notice'] = {
        'id': secrets.token_hex(8),
        'text': text,
        'created_at': datetime.now().isoformat(),
        'links': dict(data.get('links') or {}),
        'links_active': bool(data.get('links_active', True))
    }
    row['message_status'] = 'Gonderildi'
    row['message_text'] = text
    licenses[license_id] = row
    save_licenses(licenses)
    return jsonify({'success': True})


@app.post('/admin/bot')
def admin_bot():
    if not check_admin(request):
        return jsonify({'success': False, 'error': 'yetkisiz'}), 403
    data = request.get_json(silent=True) or {}
    content = str(data.get('content') or '')
    save_bot_content(content)
    return jsonify({'success': True})


@app.post('/admin/sync-all')
def admin_sync_all():
    if not check_admin(request):
        return jsonify({'success': False, 'error': 'yetkisiz'}), 403
    data = request.get_json(silent=True) or {}
    incoming_licenses = data.get('licenses') or {}
    incoming_users = data.get('users') or {}
    if isinstance(incoming_licenses, dict):
        current = load_licenses()
        for lid, row in incoming_licenses.items():
            base = dict(current.get(lid, {}))
            base.update(dict(row or {}))
            current[lid] = base
        save_licenses(current)
    if isinstance(incoming_users, dict):
        current_users = load_users()
        for uid, row in incoming_users.items():
            base = dict(current_users.get(uid, {}))
            base.update(dict(row or {}))
            current_users[uid] = base
        save_users(current_users)
    if isinstance(data.get('notice'), dict):
        save_notice(data.get('notice'))
    if isinstance(data.get('quick_links'), dict):
        save_quick_links(data.get('quick_links'))
    if 'bot_content' in data:
        save_bot_content(str(data.get('bot_content') or ''))
    return jsonify({'success': True})


@app.post('/admin/license/state')
def admin_license_state():
    if not check_admin(request):
        return jsonify({'success': False, 'error': 'yetkisiz'}), 403
    data = request.get_json(silent=True) or {}
    license_id = str(data.get('license_id') or '').strip()
    active = bool(data.get('active', True))
    licenses = load_licenses()
    row = dict(licenses.get(license_id, {}))
    if not row:
        return jsonify({'success': False, 'error': 'lisans yok'}), 404
    row['active'] = active
    row['status'] = 'active' if active else 'passive'
    licenses[license_id] = row
    save_licenses(licenses)
    return jsonify({'success': True})


@app.post('/admin/license/uid-mode')
def admin_license_uid_mode():
    if not check_admin(request):
        return jsonify({'success': False, 'error': 'yetkisiz'}), 403
    data = request.get_json(silent=True) or {}
    license_id = str(data.get('license_id') or '').strip()
    uid_mode = str(data.get('uid_mode') or 'replace').strip() or 'replace'
    licenses = load_licenses()
    row = dict(licenses.get(license_id, {}))
    if not row:
        return jsonify({'success': False, 'error': 'lisans yok'}), 404
    row['uid_mode'] = uid_mode
    row['allow_uid_change'] = uid_mode != 'fixed'
    licenses[license_id] = row
    save_licenses(licenses)
    return jsonify({'success': True})


@app.post('/admin/license/delete')
def admin_license_delete():
    if not check_admin(request):
        return jsonify({'success': False, 'error': 'yetkisiz'}), 403
    data = request.get_json(silent=True) or {}
    license_id = str(data.get('license_id') or '').strip()
    licenses = load_licenses()
    row = dict(licenses.get(license_id, {}))
    uid = str(row.get('uid') or '').strip().lower()
    revoked = load_revoked_licenses()
    if row:
        revoked.append({
            'license_id': license_id,
            'encrypted_license': str(row.get('encrypted_license') or '').strip(),
            'client_id': str(row.get('client_id') or '').strip(),
            'script_hash': str(row.get('script_hash') or '').strip(),
            'deleted_at': datetime.now().isoformat(),
            'reason': 'admin_delete'
        })
        save_revoked_licenses(revoked)
    if license_id in licenses:
        del licenses[license_id]
        save_licenses(licenses)
    if uid:
        users = load_users()
        users.pop(uid, None)
        save_users(users)
    return jsonify({'success': True, 'revoked': True})


@app.get('/admin/banned-uids')
def admin_banned_uids():
    if not check_admin(request):
        return jsonify({'success': False, 'error': 'yetkisiz'}), 403
    return jsonify({'success': True, 'items': load_banned_uids()})


@app.post('/admin/uid/ban')
def admin_uid_ban():
    if not check_admin(request):
        return jsonify({'success': False, 'error': 'yetkisiz'}), 403
    data = request.get_json(silent=True) or {}
    uid = str(data.get('uid') or '').strip().lower()
    if not uid:
        return jsonify({'success': False, 'error': 'uid gerekli'}), 400
    banned = load_banned_uids()
    licenses = load_licenses()
    users = load_users()
    matched_license_id = ''
    client_name = ''
    for lid, row in list(licenses.items()):
        row = dict(row or {})
        if str(row.get('uid') or '').strip().lower() == uid:
            row['active'] = False
            row['status'] = 'banned'
            row['last_heartbeat'] = ''
            row['sessions'] = []
            licenses[lid] = row
            matched_license_id = lid
            client_name = str(row.get('client_name') or '').strip()
    if uid in users:
        user = dict(users.get(uid) or {})
        user['status'] = 'banned'
        user['sessions'] = []
        user['active_license_id'] = ''
        users[uid] = user
        save_users(users)
    save_licenses(licenses)
    banned[uid] = {
        'uid': uid,
        'status': 'banned',
        'reason': str(data.get('reason') or 'admin').strip(),
        'created_at': datetime.now().isoformat(),
        'license_id': matched_license_id,
        'client_name': client_name,
    }
    save_banned_uids(banned)
    return jsonify({'success': True, 'uid': uid})


@app.post('/admin/uid/unban')
def admin_uid_unban():
    if not check_admin(request):
        return jsonify({'success': False, 'error': 'yetkisiz'}), 403
    data = request.get_json(silent=True) or {}
    uid = str(data.get('uid') or '').strip().lower()
    if not uid:
        return jsonify({'success': False, 'error': 'uid gerekli'}), 400
    banned = load_banned_uids()
    banned.pop(uid, None)
    save_banned_uids(banned)
    users = load_users()
    if uid in users:
        user = dict(users.get(uid) or {})
        if str(user.get('status') or '').strip().lower() == 'banned':
            user['status'] = 'active'
        users[uid] = user
        save_users(users)
    licenses = load_licenses()
    for lid, row in list(licenses.items()):
        row = dict(row or {})
        if str(row.get('uid') or '').strip().lower() == uid and str(row.get('status') or '').strip().lower() == 'banned':
            row['active'] = True
            row['status'] = 'active'
            row['last_heartbeat'] = ''
            row['sessions'] = []
            licenses[lid] = row
    save_licenses(licenses)
    return jsonify({'success': True, 'uid': uid})


@app.post('/admin/client-command')
def admin_client_command():
    if not check_admin(request):
        return jsonify({'success': False, 'error': 'yetkisiz'}), 403
    data = request.get_json(silent=True) or {}
    queue_client_command(data.get('command'), data.get('license_id'))
    return jsonify({'success': True})


@app.post('/admin/debug-files/request')
def admin_debug_files_request():
    if not check_admin(request):
        return jsonify({'success': False, 'error': 'yetkisiz'}), 403
    data = request.get_json(silent=True) or {}
    license_id = str(data.get('license_id') or '').strip()
    if not license_id:
        return jsonify({'success': False, 'error': 'lisans gerekli'}), 400
    licenses = load_licenses()
    if license_id not in licenses:
        return jsonify({'success': False, 'error': 'lisans yok'}), 404
    mode = str(data.get('mode') or '').strip().lower()
    full_package = bool(data.get('full_package') or data.get('fullPackage') or data.get('include_motor') or data.get('includeMotor'))
    if not mode:
        mode = 'files'
    command_map = {
        'files': ('files_', 'collect_debug_files'),
        'full': ('full_', 'collect_debug_files'),
        'eye': ('eye_', 'collect_debug_files'),
        'motor': ('motor_', 'collect_debug_files'),
        'template': ('template_', 'collect_debug_files'),
    }
    if mode not in command_map:
        return jsonify({'success': False, 'error': 'gecersiz istek modu'}), 400
    prefix, command = command_map[mode]
    if full_package and mode == 'files':
        mode, prefix = 'full', 'full_'
    request_id = prefix + secrets.token_hex(8)
    command_mode = 'full' if mode == 'full' else mode
    queue_client_command(f'{command}:{request_id}:{command_mode}', license_id)
    debug_files = load_debug_files()
    existing = normalize_debug_entry(license_id, debug_files.get(license_id) or {})
    existing.update({'license_id': license_id, 'requested_at': datetime.now().isoformat(), 'request_id': request_id})
    debug_files[license_id] = existing
    save_debug_files(debug_files)
    return jsonify({
        'success': True,
        'request_id': request_id,
        'mode': mode,
        'full_package': mode == 'full',
        'online': is_license_online(licenses.get(license_id) or {}),
    })


@app.post('/admin/debug-files/request-all')
def admin_debug_files_request_all():
    if not check_admin(request):
        return jsonify({'success': False, 'error': 'yetkisiz'}), 403
    licenses = load_licenses()
    debug_files = load_debug_files()
    request_id = 'light_' + secrets.token_hex(8)
    count = 0
    now = datetime.now().isoformat()
    for license_id, row in licenses.items():
        row = dict(row or {})
        if not row.get('active', True) or str(row.get('status') or 'active').lower() != 'active':
            continue
        queue_client_command(f'collect_debug_files:{request_id}', license_id)
        existing = normalize_debug_entry(license_id, debug_files.get(license_id) or {})
        existing.update({'license_id': license_id, 'requested_at': now, 'request_id': request_id})
        debug_files[license_id] = existing
        count += 1
    save_debug_files(debug_files)
    return jsonify({'success': True, 'request_id': request_id, 'queued': count})


@app.get('/admin/debug-files/<license_id>')
def admin_debug_files_get(license_id):
    if not check_admin(request):
        return jsonify({'success': False, 'error': 'yetkisiz'}), 403
    license_id = str(license_id or '').strip()
    package_id = str(request.args.get('package_id') or '').strip()
    data = normalize_debug_entry(license_id, load_debug_files().get(license_id) or {})
    package = get_debug_package(data, package_id)
    if not package.get('files'):
        return jsonify({'success': False, 'error': 'dosya bekleniyor'}), 404
    return jsonify({'success': True, 'debug': package, 'history_count': len(data.get('history') or [])})


@app.delete('/admin/debug-files/<license_id>')
def admin_debug_files_delete(license_id):
    if not check_admin(request):
        return jsonify({'success': False, 'error': 'yetkisiz'}), 403
    license_id = str(license_id or '').strip()
    package_id = str(request.args.get('package_id') or '').strip()
    debug_files = load_debug_files()
    if license_id in debug_files and package_id:
        entry = normalize_debug_entry(license_id, debug_files.get(license_id) or {})
        history = [pkg for pkg in (entry.get('history') or []) if str(pkg.get('package_id') or '') != package_id]
        if history:
            latest = history[0]
            entry.update({
                'updated_at': latest.get('updated_at') or '',
                'request_id': latest.get('request_id') or '',
                'package_id': latest.get('package_id') or '',
                'package_type': latest.get('package_type') or '',
                'reason': latest.get('reason') or '',
                'files': latest.get('files') or {},
                'history': history,
            })
            debug_files[license_id] = entry
        else:
            debug_files.pop(license_id, None)
        save_debug_files(debug_files)
    elif license_id in debug_files:
        debug_files.pop(license_id, None)
        save_debug_files(debug_files)
    return jsonify({'success': True})


@app.get('/admin/debug-files')
def admin_debug_files_list():
    if not check_admin(request):
        return jsonify({'success': False, 'error': 'yetkisiz'}), 403
    licenses = load_licenses()
    items = []
    for license_id, data in load_debug_files().items():
        data = normalize_debug_entry(license_id, data)
        history = data.get('history') or []
        if not history:
            continue
        row = dict(licenses.get(license_id, {}))
        for package in history:
            files = package.get('files') or {}
            if not files:
                continue
            items.append({
                'license_id': license_id,
                'package_id': package.get('package_id') or '',
                'package_type': package.get('package_type') or '',
                'client_name': row.get('client_name') or license_id,
                'uid': package.get('uid') or data.get('uid') or row.get('uid') or '',
                'created_at': package.get('created_at') or '',
                'updated_at': package.get('updated_at') or package.get('created_at') or '',
                'request_id': package.get('request_id') or '',
                'reason': package.get('reason') or '',
                'file_names': list(files.keys()),
                'sizes': {name: len(str(value or '')) for name, value in files.items()}
            })
    items.sort(key=lambda item: str(item.get('updated_at') or ''), reverse=True)
    return jsonify({'success': True, 'items': items})


def _b64url_decode(value):
    raw = str(value or '').encode('ascii')
    return base64.urlsafe_b64decode(raw + b'=' * (-len(raw) % 4))


def _canonical_digest(value):
    def wire(item):
        if isinstance(item, dict):
            return {str(key): wire(val) for key, val in item.items()}
        if isinstance(item, (list, tuple)):
            return [wire(val) for val in item]
        return item
    raw = json.dumps(wire(value), ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')
    return hashlib.sha256(raw).hexdigest()


def verify_sunflower_release(bundle):
    try:
        manifest_raw = _b64url_decode(bundle.get('release_manifest'))
        signature = base64.b64decode(str(bundle.get('release_signature') or ''), validate=True)
        pss.new(RSA.import_key(SUNFLOWER_RELEASE_PUBLIC_KEY), salt_bytes=32).verify(SHA256.new(manifest_raw), signature)
        manifest = json.loads(manifest_raw.decode('utf-8'))
        expected = {
            'schema': 1, 'product': 'sunflower', 'version': str(bundle.get('version') or ''),
            'release_sequence': int(bundle.get('release_sequence') or 0),
            'release_id': str(bundle.get('release_id') or ''),
            'published_at': str(bundle.get('published_at') or ''),
            'source_sha256': hashlib.sha256(str(bundle.get('source') or '').encode('utf-8')).hexdigest(),
            'catalog_sha256': _canonical_digest(bundle.get('brain_catalog') or {}),
            'contract_sha256': _canonical_digest(bundle.get('runtime_contract') or {}),
        }
        return expected['release_sequence'] > 0 and all(str(manifest.get(k)) == str(v) for k, v in expected.items())
    except Exception:
        return False


def load_python_licenses():
    data = load_json(PYTHON_LICENSES_FILE, {})
    return data if isinstance(data, dict) else {}


def save_python_licenses(data):
    save_json(PYTHON_LICENSES_FILE, data if isinstance(data, dict) else {})


def load_python_bundle():
    data = load_json(PYTHON_BUNDLE_FILE, {})
    return data if isinstance(data, dict) else {}


def save_python_bundle(data):
    save_json(PYTHON_BUNDLE_FILE, data if isinstance(data, dict) else {})


def python_bundle_meta():
    bundle = load_python_bundle()
    return {
        'version': str(bundle.get('version') or ''),
        'source_sha256': str(bundle.get('source_sha256') or ''),
        'model_count': len(bundle.get('brain_catalog') or {}),
        'product': 'sunflower',
        'release_id': str(bundle.get('release_id') or ''),
        'release_sequence': int(bundle.get('release_sequence') or 0),
        'published_at': str(bundle.get('published_at') or ''),
    }


def find_python_license_by_key(key):
    key_hash = hashlib.sha256(str(key or '').strip().encode('utf-8')).hexdigest()
    for license_id, row in load_python_licenses().items():
        stored_hash = str((row or {}).get('key_hash') or '')
        if stored_hash and hmac.compare_digest(stored_hash, key_hash):
            return str(license_id), dict(row or {})
    return '', None


def purge_python_sessions(license_id):
    for token_hash, session in list(python_sessions.items()):
        if str((session or {}).get('license_id') or '') == str(license_id or ''):
            python_sessions.pop(token_hash, None)


def require_python_session(token):
    token_hash = hashlib.sha256(str(token or '').encode('utf-8')).hexdigest()
    session = python_sessions.get(token_hash)
    if not session or time.time() - float(session.get('created_at') or 0) > max(900, SESSION_TTL_SECONDS):
        python_sessions.pop(token_hash, None)
        return None, '', None, (jsonify({'success': False, 'error': 'Oturum gecersiz'}), 401)
    license_id = str(session.get('license_id') or '')
    row = dict(load_python_licenses().get(license_id) or {})
    if not row or row.get('active') is False:
        return None, license_id, row, (jsonify({'success': False, 'error': 'Key pasif veya gecersiz'}), 403)
    if row.get('tamper_locked') is True:
        return None, license_id, row, (jsonify({'success': False, 'error': 'BANNED'}), 423)
    return session, license_id, row, None


def verify_python_device_proof(data, device_id, commitment):
    challenge_id = str(data.get('challenge_id') or '')
    challenge = python_auth_challenges.pop(challenge_id, None)
    if not challenge or time.time() - float(challenge.get('created_at') or 0) > 120:
        raise ValueError('Cihaz dogrulama istegi suresi doldu')
    proof_raw = _b64url_decode(data.get('proof_payload'))
    proof = json.loads(proof_raw.decode('utf-8'))
    expected = {
        'challenge': str(challenge['challenge']), 'challenge_id': challenge_id,
        'client_version': str(data.get('client_version') or ''), 'device_id': device_id,
        'fragment_commitment': commitment, 'product': 'sunflower',
    }
    if challenge.get('device_id') != device_id or challenge.get('product') != 'sunflower':
        raise ValueError('Cihaz istegi eslesmedi')
    if any(str(proof.get(k)) != str(v) for k, v in expected.items()):
        raise ValueError('Cihaz kaniti eslesmedi')
    public_key = RSA.import_key(str(data.get('device_public_key') or '').encode('ascii'))
    public_der = public_key.export_key(format='DER')
    key_id = hashlib.sha256(public_der).hexdigest()
    if not hmac.compare_digest(key_id, str(data.get('device_key_id') or '').lower()):
        raise ValueError('Cihaz anahtari eslesmedi')
    pss.new(public_key, salt_bytes=32).verify(
        SHA256.new(proof_raw), base64.b64decode(str(data.get('proof_signature') or ''), validate=True)
    )
    return key_id, public_key.export_key().decode('ascii')


def encrypt_python_bundle(bundle, session):
    salt = secrets.token_urlsafe(24)
    material = (
        'nexus-dual-v1|' + str(session.get('key_hash') or '') + '|' +
        str(session.get('fragment_commitment') or '') + '|' +
        str(session.get('device_id') or '') + '|' + salt
    ).encode('utf-8')
    cipher = AES.new(hashlib.sha256(material).digest(), AES.MODE_GCM)
    ciphertext, tag = cipher.encrypt_and_digest(json.dumps(bundle, ensure_ascii=False, separators=(',', ':')).encode('utf-8'))
    return {
        'algorithm': 'NEXUS-DUAL-AES-256-GCM', 'salt': salt,
        'nonce': base64.b64encode(cipher.nonce).decode('ascii'),
        'ciphertext': base64.b64encode(ciphertext).decode('ascii'),
        'tag': base64.b64encode(tag).decode('ascii'),
    }


@app.post('/api/python/auth/challenge')
def python_auth_challenge():
    data = request.get_json(silent=True) or {}
    product = str(data.get('product') or '').lower()
    device_id = str(data.get('device_id') or '').lower()
    if product != 'sunflower' or len(device_id) != 64 or any(ch not in '0123456789abcdef' for ch in device_id):
        return jsonify({'success': False, 'error': 'Guvenli cihaz istegi gecersiz'}), 400
    now = time.time()
    for key, row in list(python_auth_challenges.items()):
        if now - float((row or {}).get('created_at') or 0) > 120:
            python_auth_challenges.pop(key, None)
    challenge_id, challenge = secrets.token_urlsafe(24), secrets.token_urlsafe(48)
    python_auth_challenges[challenge_id] = {'challenge': challenge, 'product': product, 'device_id': device_id, 'created_at': now}
    return jsonify({'success': True, 'challenge_id': challenge_id, 'challenge': challenge, 'expires_in': 120})


@app.post('/api/python/auth')
def python_auth():
    data = request.get_json(silent=True) or {}
    if str(data.get('product') or '').lower() != 'sunflower':
        return jsonify({'success': False, 'error': 'Urun kimligi gecersiz'}), 400
    key = str(data.get('license_key') or '').strip()
    device_id = str(data.get('device_id') or '').lower()
    disk_hwid = str(data.get('disk_hwid') or '').lower()
    commitment = str(data.get('fragment_commitment') or '').lower()
    license_id, row = find_python_license_by_key(key)
    if not row or row.get('active') is False:
        return jsonify({'success': False, 'error': 'Key pasif veya gecersiz'}), 403
    if row.get('tamper_locked') is True:
        return jsonify({'success': False, 'error': 'BANNED'}), 423
    if len(device_id) != 64 or len(commitment) != 64:
        return jsonify({'success': False, 'error': 'Cihaz/lisans bilgisi eksik'}), 400
    try:
        device_key_id, device_public_key = verify_python_device_proof(data, device_id, commitment)
    except Exception:
        return jsonify({'success': False, 'error': 'Cihaz imzasi gecersiz'}), 401
    bound_device = str(row.get('device_id') or '').lower()
    bound_disk = str(row.get('disk_hwid') or '').lower()
    bound_key = str(row.get('device_key_id') or '').lower()
    if bound_device and not hmac.compare_digest(bound_device, device_id):
        return jsonify({'success': False, 'error': 'Lisans baska cihaza bagli'}), 403
    if bound_disk and disk_hwid and not hmac.compare_digest(bound_disk, disk_hwid):
        return jsonify({'success': False, 'error': 'Disk HWID eslesmedi'}), 403
    if bound_key and not hmac.compare_digest(bound_key, device_key_id):
        same_machine = bool(bound_device and bound_disk and disk_hwid and hmac.compare_digest(bound_device, device_id) and hmac.compare_digest(bound_disk, disk_hwid))
        if not same_machine:
            return jsonify({'success': False, 'error': 'Lisans baska cihaz anahtarina bagli'}), 403
        purge_python_sessions(license_id)
        row['device_key_rotated_at'] = datetime.now().isoformat()
    row.update({
        'device_id': device_id, 'disk_hwid': disk_hwid,
        'device_name': str(data.get('device_name') or '')[:100],
        'device_key_id': device_key_id, 'device_public_key': device_public_key,
        'last_login': datetime.now().isoformat(), 'last_heartbeat': datetime.now().isoformat(), 'status': 'online',
    })
    licenses = load_python_licenses(); licenses[license_id] = row; save_python_licenses(licenses)
    token = secrets.token_urlsafe(40)
    python_sessions[hashlib.sha256(token.encode()).hexdigest()] = {
        'license_id': license_id, 'device_id': device_id,
        'key_hash': hashlib.sha256(key.encode()).hexdigest(),
        'fragment_commitment': commitment, 'created_at': time.time(), 'device_key_id': device_key_id,
        'last_persisted_heartbeat': time.time(),
    }
    return jsonify({'success': True, 'session_token': token, 'client_name': row.get('client_name') or 'Sunflower User', 'bundle_meta': python_bundle_meta()})


@app.post('/api/python/update-ticket')
def python_update_ticket():
    data = request.get_json(silent=True) or {}
    session, _license_id, _row, error = require_python_session(data.get('session_token'))
    if error: return error
    ticket = secrets.token_urlsafe(48)
    session['update_ticket_hash'] = hashlib.sha256(ticket.encode()).hexdigest()
    session['update_ticket_expires'] = time.time() + 120
    return jsonify({'success': True, 'update_ticket': ticket, 'expires_in': 120})


@app.post('/api/python/update')
def python_update():
    data = request.get_json(silent=True) or {}
    session, _license_id, _row, error = require_python_session(data.get('session_token'))
    if error: return error
    supplied = hashlib.sha256(str(data.get('update_ticket') or '').encode()).hexdigest()
    stored = str(session.pop('update_ticket_hash', '') or '')
    expires = float(session.pop('update_ticket_expires', 0) or 0)
    if not stored or not hmac.compare_digest(stored, supplied) or time.time() > expires:
        return jsonify({'success': False, 'error': 'Paket bileti gecersiz veya kullanilmis'}), 401
    if not hmac.compare_digest(str(data.get('fragment_commitment') or '').lower(), str(session.get('fragment_commitment') or '')):
        return jsonify({'success': False, 'error': 'Cihaz anahtar parcasi degisti'}), 403
    bundle = load_python_bundle()
    if not bundle.get('version') or not bundle.get('source') or not bundle.get('brain_catalog') or not bundle.get('runtime_contract'):
        return jsonify({'success': False, 'error': 'Sunflower EXE bot paketi sunucuda eksik'}), 503
    return jsonify({'success': True, 'bundle': encrypt_python_bundle(bundle, session), 'bundle_meta': python_bundle_meta()})


@app.post('/api/python/update-meta')
def python_update_meta():
    data = request.get_json(silent=True) or {}
    _session, _license_id, _row, error = require_python_session(data.get('session_token'))
    if error: return error
    return jsonify({'success': True, 'bundle_meta': python_bundle_meta()})


@app.post('/api/python/heartbeat')
def python_heartbeat():
    data = request.get_json(silent=True) or {}
    session, license_id, row, error = require_python_session(data.get('session_token'))
    if error: return error
    now = time.time()
    # Heartbeats are frequent; keep liveness in memory and persist at most once
    # every five minutes. This protects the D1 quota without weakening auth.
    if now - float(session.get('last_persisted_heartbeat') or 0) >= 300:
        row['last_heartbeat'] = datetime.now().isoformat(); row['status'] = 'online'
        licenses = load_python_licenses(); licenses[license_id] = row; save_python_licenses(licenses)
        session['last_persisted_heartbeat'] = now
    return jsonify({'success': True, 'command': None, 'environment': 'SUNFLOWER EXE SERVER'})


@app.post('/api/python/security/report')
def python_security_report():
    data = request.get_json(silent=True) or {}
    _session, license_id, row, error = require_python_session(data.get('session_token'))
    if error: return error
    evidence_hash = str(data.get('evidence_hash') or '').lower()
    if str(data.get('event_code') or '').upper() != 'DEVTOOLS_TARGET_CONFIRMED' or int(data.get('observed_count') or 0) < 2:
        return jsonify({'success': False, 'error': 'Guvenlik kaniti yetersiz'}), 400
    if len(evidence_hash) != 64 or any(ch not in '0123456789abcdef' for ch in evidence_hash):
        return jsonify({'success': False, 'error': 'Guvenlik kaniti gecersiz'}), 400
    row.update({'tamper_locked': True, 'tamper_code': 'F12_BANNED', 'tamper_at': datetime.now().isoformat(), 'tamper_evidence_hash': evidence_hash, 'status': 'f12_banned'})
    licenses = load_python_licenses(); licenses[license_id] = row; save_python_licenses(licenses)
    purge_python_sessions(license_id)
    return jsonify({'success': True, 'locked': True, 'code': 'F12_BANNED'})


@app.get('/admin/python-licenses')
def admin_python_licenses():
    if not check_admin(request): return jsonify({'success': False, 'error': 'yetkisiz'}), 401
    rows = load_python_licenses()
    safe = []
    for license_id, row in rows.items():
        item = dict(row or {}); item.pop('device_public_key', None); item.pop('key_hash', None)
        item['license_id'] = str(license_id)
        item['encrypted_license'] = decrypt_secret_value(item.get('encrypted_license'))
        safe.append(item)
    return jsonify({'success': True, 'licenses': safe})


@app.post('/admin/python-license/create')
def admin_python_license_create():
    if not check_admin(request): return jsonify({'success': False, 'error': 'yetkisiz'}), 401
    data = request.get_json(silent=True) or {}
    key = str(data.get('encrypted_license') or data.get('key') or '').strip()
    if not key:
        key = 'PYS-' + '-'.join(secrets.token_hex(3).upper() for _ in range(4))
    existing_id, _existing = find_python_license_by_key(key)
    if existing_id:
        return jsonify({'success': False, 'error': 'Bu key zaten kullaniliyor'}), 409
    license_id = 'sun_' + secrets.token_hex(8)
    row = {'license_id': license_id, 'client_name': str(data.get('client_name') or data.get('name') or license_id)[:120], 'key_hash': hashlib.sha256(key.encode()).hexdigest(), 'encrypted_license': encrypt_secret_value(key), 'active': True, 'status': 'active', 'platform': 'sunflower_desktop', 'created_at': datetime.now().isoformat(), 'device_id': '', 'disk_hwid': '', 'device_name': ''}
    licenses = load_python_licenses(); licenses[license_id] = row; save_python_licenses(licenses)
    visible = dict(row); visible.pop('key_hash', None); visible['encrypted_license'] = key
    return jsonify({'success': True, 'license_id': license_id, 'encrypted_license': key, 'license': visible})


def _python_admin_row(data):
    license_id = str((data or {}).get('license_id') or '')
    licenses = load_python_licenses(); row = dict(licenses.get(license_id) or {})
    return license_id, row, licenses


@app.post('/admin/python-license/state')
def admin_python_license_state():
    if not check_admin(request): return jsonify({'success': False, 'error': 'yetkisiz'}), 401
    data = request.get_json(silent=True) or {}; license_id, row, licenses = _python_admin_row(data)
    if not row: return jsonify({'success': False, 'error': 'Lisans bulunamadi'}), 404
    row['active'] = bool(data.get('active', True)); row['status'] = 'active' if row['active'] else 'inactive'; licenses[license_id] = row; save_python_licenses(licenses)
    if not row['active']: purge_python_sessions(license_id)
    return jsonify({'success': True, 'license': row})


@app.post('/admin/python-license/key')
def admin_python_license_key():
    if not check_admin(request): return jsonify({'success': False, 'error': 'yetkisiz'}), 401
    data = request.get_json(silent=True) or {}; license_id, row, licenses = _python_admin_row(data)
    if not row: return jsonify({'success': False, 'error': 'Lisans bulunamadi'}), 404
    key = str(data.get('encrypted_license') or data.get('key') or '').strip()
    if not key: return jsonify({'success': False, 'error': 'Yeni key bos olamaz'}), 400
    other_id, _other = find_python_license_by_key(key)
    if other_id and other_id != license_id:
        return jsonify({'success': False, 'error': 'Bu key zaten kullaniliyor'}), 409
    row['key_hash'] = hashlib.sha256(key.encode()).hexdigest()
    row['encrypted_license'] = encrypt_secret_value(key)
    for field in ('device_id', 'disk_hwid', 'device_name', 'device_key_id', 'device_public_key', 'first_device_bind_at', 'last_heartbeat'):
        row.pop(field, None)
    purge_python_sessions(license_id); licenses[license_id] = row; save_python_licenses(licenses)
    visible = dict(row); visible.pop('key_hash', None); visible.pop('device_public_key', None); visible['encrypted_license'] = key
    return jsonify({'success': True, 'license': visible})


@app.post('/admin/python-license/device-reset')
def admin_python_license_device_reset():
    if not check_admin(request): return jsonify({'success': False, 'error': 'yetkisiz'}), 401
    data = request.get_json(silent=True) or {}; license_id, row, licenses = _python_admin_row(data)
    if not row: return jsonify({'success': False, 'error': 'Lisans bulunamadi'}), 404
    for field in ('device_id', 'disk_hwid', 'device_name', 'device_key_id', 'device_public_key', 'first_device_bind_at', 'last_heartbeat'):
        row.pop(field, None)
    purge_python_sessions(license_id); licenses[license_id] = row; save_python_licenses(licenses)
    return jsonify({'success': True, 'license': row})


@app.post('/admin/python-license/tamper-unlock')
def admin_python_license_tamper_unlock():
    if not check_admin(request): return jsonify({'success': False, 'error': 'yetkisiz'}), 401
    data = request.get_json(silent=True) or {}; license_id, row, licenses = _python_admin_row(data)
    if not row: return jsonify({'success': False, 'error': 'Lisans bulunamadi'}), 404
    for field in ('tamper_locked', 'tamper_code', 'tamper_at', 'tamper_evidence_hash'):
        row.pop(field, None)
    row['status'] = 'active' if row.get('active', True) else 'inactive'; purge_python_sessions(license_id); licenses[license_id] = row; save_python_licenses(licenses)
    return jsonify({'success': True, 'license': row})


@app.post('/admin/python-license/delete')
def admin_python_license_delete():
    if not check_admin(request): return jsonify({'success': False, 'error': 'yetkisiz'}), 401
    data = request.get_json(silent=True) or {}; license_id, row, licenses = _python_admin_row(data)
    if not row: return jsonify({'success': False, 'error': 'Lisans bulunamadi'}), 404
    purge_python_sessions(license_id); licenses.pop(license_id, None); save_python_licenses(licenses)
    return jsonify({'success': True})


@app.post('/admin/python-bot')
def admin_python_bot():
    if not check_admin(request): return jsonify({'success': False, 'error': 'yetkisiz'}), 401
    data = request.get_json(silent=True) or {}; bundle = dict(data.get('bundle') or {})
    source = str(bundle.get('source') or '')
    if not bundle.get('version') or not source or not bundle.get('brain_catalog') or not bundle.get('runtime_contract'):
        return jsonify({'success': False, 'error': 'Sunflower EXE source/beyin/kontrat eksik'}), 400
    if len(source.encode('utf-8')) > 7_000_000:
        return jsonify({'success': False, 'error': 'Sunflower EXE paketi boyut sinirini asti'}), 413
    bundle['product'] = 'sunflower'; bundle['client_id'] = 'nexus-sunflower-python'; bundle['source_sha256'] = hashlib.sha256(source.encode()).hexdigest()
    if not verify_sunflower_release(bundle):
        return jsonify({'success': False, 'error': 'Sunflower yayin imzasi gecersiz'}), 400
    current = load_python_bundle()
    if int(current.get('release_sequence') or 0) >= int(bundle.get('release_sequence') or 0):
        return jsonify({'success': False, 'error': 'Eski veya tekrar kullanilan yayin sirasi reddedildi'}), 409
    save_python_bundle(bundle)
    return jsonify({'success': True, 'version': str(bundle.get('version') or ''), 'bundle_meta': python_bundle_meta()})


@app.post('/check_command')
def compat_check_command_post():
    return api_check_command()


@app.get('/check_command')
def compat_check_command_get():
    return api_check_command()


def api_check_command():
    bot_auth, error = require_bot_identity(request)
    if error:
        return error
    uid = bot_auth['uid']
    license_id = bot_auth['license_id']
    command = pop_bot_command(license_id, uid)
    if command:
        return jsonify({'command': command.get('command') or 'wait'})
    if last_bot_status.get('level_missing'):
        return jsonify({'command': 'reload_levels'})
    return jsonify({'command': 'wait'})


@app.post('/captcha_alert')
def compat_captcha_alert():
    bot_auth, error = require_bot_identity(request)
    if error:
        return error
    data = request.get_json(silent=True) or {}
    last_bot_status['captcha_waiting'] = True
    last_bot_status['captcha_game_id'] = data.get('game_id')
    row = dict(bot_auth.get('license') or {})
    if row and str(row.get('telegram_token') or '').strip() and str(row.get('telegram_chat_id') or '').strip():
        send_captcha_telegram_menu(row, data.get('game_id'))
    return jsonify({'success': True, 'license_id': bot_auth['license_id']})


@app.post('/level_missing')
def compat_level_missing():
    bot_auth, error = require_bot_identity(request)
    if error:
        return error
    data = request.get_json(silent=True) or {}
    last_bot_status['level_missing'] = True
    last_bot_status['missing_level_info'] = data
    row = dict(bot_auth.get('license') or {})
    if row and str(row.get('telegram_token') or '').strip() and str(row.get('telegram_chat_id') or '').strip():
        send_license_telegram_menu(row, tg_text(row, 'level_missing', game=data.get('game_id'), level=data.get('level')))
    return jsonify({'success': True, 'license_id': bot_auth['license_id']})


@app.route('/bot/status', methods=['GET', 'POST'])
def compat_bot_status():
    bot_auth, error = require_bot_identity(request)
    if error:
        return error
    if request.method == 'POST':
        data = request.get_json(silent=True) or {}
        last_bot_status.update({
            'updated_at': datetime.now().isoformat(),
            'uid': bot_auth['uid'],
            'license_id': bot_auth['license_id'],
            'status_text': str(data.get('status_text') or last_bot_status.get('status_text') or 'Ready'),
            'captcha_waiting': bool(data.get('captcha_waiting', last_bot_status.get('captcha_waiting', False))),
            'captcha_game_id': data.get('current_game') if data.get('captcha_waiting') else last_bot_status.get('captcha_game_id'),
            'ready_games_count': int(data.get('ready_games_count', last_bot_status.get('ready_games_count', 0)) or 0),
            'total_loaded_games': int(data.get('total_loaded_games', last_bot_status.get('total_loaded_games', 0)) or 0),
            'total_played_games': int(data.get('total_played_games', last_bot_status.get('total_played_games', 0)) or 0),
            'total_power': int(data.get('total_power', last_bot_status.get('total_power', 0)) or 0),
            'history_count': int(data.get('history_count', last_bot_status.get('history_count', 0)) or 0),
        })
        return jsonify({'success': True, 'status': last_bot_status})
    return jsonify({'success': True, 'status': last_bot_status})


@app.post('/bot/command')
def compat_bot_command():
    bot_auth, error = require_bot_identity(request)
    if error:
        return error
    data = request.get_json(silent=True) or {}
    command = str(data.get('command') or '').strip().lower()
    queue_client_command(command, bot_auth['license_id'])
    return jsonify({'success': True, 'license_id': bot_auth['license_id']})


if __name__ == '__main__':
    log_event(f'sunflower server started on {HOST}:{PORT}')
    threading.Thread(target=poll_all_telegram_bots, daemon=True).start()
    app.run(host=HOST, port=PORT, debug=False)
