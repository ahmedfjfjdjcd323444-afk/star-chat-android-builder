# -*- coding: utf-8 -*-
"""
Star Chat Android - وحدة الخدمات الخلفية (بدون واجهة)
منقولة من نسخة الويندوز v1.1.8: Supabase REST + Realtime + رفع الملفات + التحديثات
جميع المكتبات الخاصة بويندوز (wx/winreg/sounddevice/ffmpeg) مستبدلة بمكتبات أندرويد.
"""

import os
import re
import json
import time
import uuid
import shutil
import tempfile
import threading
from datetime import datetime, timezone

import requests

from _translations import TRANSLATIONS

APP_VERSION = "1.0.2"

SUPABASE_URL = "https://kezomrwxuvbinvpwtnmo.supabase.co"
SUPABASE_KEY = "sb_publishable_aMco30LOD-YdTuOL1Denyw_NojYcytk"
STORAGE_BUCKET = "voice-messages"

UPDATE_MANIFEST_URL = (
    "https://raw.githubusercontent.com/"
    "ahmedfjfjdjcd323444-afk/star-chat-android-updates/main/version.json"
)

HEADERS = {
    "apikey": SUPABASE_KEY,
    "Authorization": f"Bearer {SUPABASE_KEY}",
    "Content-Type": "application/json",
    "User-Agent": f"StarChat-Android/{APP_VERSION}",
}

CATBOX_API_URL = "https://catbox.moe/user/api.php"
PIXELDRAIN_API_URL = "https://pixeldrain.com/api/file"
FILEBIN_BASE_URL = "https://filebin.net"
CATBOX_BLOCKED_EXTS = {".exe", ".scr", ".cpl", ".doc", ".jar"}

FILE_SIZE_CATBOX_LIMIT = 200 * 1024 * 1024
FILE_SIZE_SUPABASE_FALLBACK_LIMIT = 40 * 1024 * 1024


# ============================================================
# الإعدادات المحلية (بديل الريجستري - ملف JSON في مجلد التطبيق)
# ============================================================

class SettingsStore:
    """إعدادات التطبيق في ملف JSON داخل مجلد بيانات التطبيق على أندرويد."""

    def __init__(self, base_dir):
        self.base_dir = base_dir
        try:
            os.makedirs(base_dir, exist_ok=True)
        except Exception:
            pass
        self.path = os.path.join(base_dir, "starchat_settings.json")

    def _load(self):
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                return json.load(fh)
        except Exception:
            return {}

    def _save(self, data):
        try:
            with open(self.path, "w", encoding="utf-8") as fh:
                json.dump(data, fh, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def get(self, key, default=None):
        return self._load().get(key, default)

    def set(self, key, value):
        data = self._load()
        data[key] = value
        self._save(data)

    def delete(self, key):
        data = self._load()
        if key in data:
            del data[key]
            self._save(data)

    def clear_session(self):
        for key in ("access_token", "refresh_token", "user_id",
                    "username", "display_name"):
            self.delete(key)


# ============================================================
# نظام اللغتين (عربي / إنجليزي) - محفوظ في ملف الإعدادات
# ============================================================

_app_language = "ar"


def set_language(lang):
    global _app_language
    _app_language = lang if lang in ("ar", "en") else "ar"


def get_language():
    return _app_language


def TR(text):
    """ترجمة نص الواجهة حسب اللغة الحالية."""
    if _app_language == "en" and isinstance(text, str):
        return TRANSLATIONS.get(text, text)
    return text


def display_text(text):
    """تهيئة النص العربي للعرض في Kivy (تشكيل الحروف + اتجاه RTL)."""
    if not isinstance(text, str) or not text:
        return text
    try:
        import arabic_reshaper
        from bidi.algorithm import get_display
    except Exception:
        return text
    if re.search(r"[\u0600-\u06FF]", text):
        try:
            return get_display(arabic_reshaper.reshape(text))
        except Exception:
            return text
    return text


# ============================================================
# أدوات عامة
# ============================================================

def safe_json(response):
    try:
        return response.json()
    except Exception:
        return None


def get_auth_headers(access_token):
    headers = HEADERS.copy()
    headers["Authorization"] = f"Bearer {access_token}"
    return headers


def format_file_size(size_bytes):
    if not size_bytes or size_bytes <= 0:
        return None
    size = float(size_bytes)
    for label, factor in (("GB", 1024 ** 3), ("MB", 1024 ** 2), ("KB", 1024)):
        if size >= factor:
            return f"{size / factor:.1f} {label}"
    return f"{int(size)} B"


def get_message_preview_text(msg):
    message_type = msg.get("message_type", "text")
    if message_type == "voice":
        duration = msg.get("voice_duration_ms")
        if duration:
            total_seconds = int(duration / 1000)
            return (
                f"[{TR('رسالة صوتية')} "
                f"{total_seconds // 60:02d}:{total_seconds % 60:02d}]"
            )
        return "[رسالة صوتية]"
    if message_type == "file":
        file_name = (
            msg.get("file_name") or msg.get("body")
            or msg.get("message_text") or "ملف"
        )
        return f"📎 {file_name}"
    content = msg.get("body") or msg.get("message_text") or ""
    return content or "[رسالة محذوفة]"


def format_local_time(iso_str):
    """تحويل طابع زمني UTC من السيرفر إلى توقيت الجهاز المحلي."""
    if not iso_str:
        return ""
    try:
        txt = str(iso_str).strip()
        if txt.endswith("Z"):
            txt = txt[:-1] + "+00:00"
        dt = datetime.fromisoformat(txt)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        local_dt = dt.astimezone()
        return local_dt.strftime("%Y-%m-%d %H:%M")
    except Exception:
        return str(iso_str)


def extract_file_url(value):
    """استخراج الرابط النقي من صيغة التخزين القديمة/الجديدة."""
    if value is None:
        return None
    if isinstance(value, (list, tuple)):
        for item in value:
            if isinstance(item, str) and item.startswith("http"):
                return item
        return None
    text = str(value).strip()
    if text.startswith("http"):
        return text
    match = re.search(r'"(https?://[^"]+)"', text)
    return match.group(1) if match else None


def upload_with_retries(upload_fn, attempts=3, base_delay=2.0):
    last_error = None
    for attempt in range(1, attempts + 1):
        try:
            return upload_fn()
        except Exception as exc:
            last_error = exc
            if attempt < attempts:
                time.sleep(base_delay * (2 ** (attempt - 1)))
    raise last_error


# ============================================================
# المصادقة (نفس نظام نسخة الويندوز تماماً)
# ============================================================

def rpc_get_login_email(username):
    response = requests.post(
        f"{SUPABASE_URL}/rest/v1/rpc/get_login_email",
        headers=HEADERS,
        json={"p_username": username},
        timeout=20,
    )
    if response.status_code in (200, 201):
        return response.json()
    return None


def login(identifier, password):
    """دخول باسم المستخدم أو البريد + كلمة المرور.
    يعيد dict فيه access_token و refresh_token و user و email."""
    email_addr = identifier
    if "@" not in identifier:
        email_addr = rpc_get_login_email(identifier)
        if not email_addr:
            raise Exception(TR("اسم المستخدم غير موجود."))
    response = requests.post(
        f"{SUPABASE_URL}/auth/v1/token?grant_type=password",
        headers=HEADERS,
        json={"email": email_addr, "password": password},
        timeout=20,
    )
    if response.status_code != 200:
        raise Exception(TR("فشل تسجيل الدخول. تأكد من اسم المستخدم أو البريد الإلكتروني وكلمة المرور."))
    data = response.json()
    return {
        "access_token": data.get("access_token"),
        "refresh_token": data.get("refresh_token"),
        "user": data.get("user") or {},
        "email": email_addr,
    }


def refresh_session(refresh_token):
    response = requests.post(
        f"{SUPABASE_URL}/auth/v1/token?grant_type=refresh_token",
        headers=HEADERS,
        json={"refresh_token": refresh_token},
        timeout=20,
    )
    if response.status_code != 200:
        return None
    data = response.json()
    return {
        "access_token": data.get("access_token"),
        "refresh_token": data.get("refresh_token"),
        "user": data.get("user") or {},
    }


def signup(email, password, username, full_name):
    response = requests.post(
        f"{SUPABASE_URL}/auth/v1/signup",
        headers=HEADERS,
        json={
            "email": email,
            "password": password,
            "data": {"username": username, "full_name": full_name},
        },
        timeout=20,
    )
    if response.status_code not in (200, 201):
        data = safe_json(response)
        raise Exception((data or {}).get("msg") or response.text[:200])


# ============================================================
# الأصدقاء والبحث والملف الشخصي
# ============================================================

class SupabaseAPI:
    """عميل REST موحد لجداول Supabase."""

    def __init__(self, access_token):
        self.access_token = access_token

    def headers(self, prefer=None):
        headers = get_auth_headers(self.access_token)
        if prefer:
            headers["Prefer"] = prefer
        return headers

    def call(self, method, table, params=None, payload=None, prefer=None):
        url = f"{SUPABASE_URL}/rest/v1/{table}"
        response = requests.request(
            method, url,
            headers=self.headers(prefer),
            params=params, json=payload, timeout=20,
        )
        if response.status_code not in (200, 201, 204):
            raise Exception(response.text or f"HTTP {response.status_code}")
        if response.status_code == 204 or not response.text:
            return []
        return safe_json(response) or []


def load_friends_and_requests(api, user_id):
    """يعيد (الأصدقاء المقبولون مع أسمائهم، الطلبات الواردة مع أسمائها)."""
    rows = api.call("GET", "friend_requests", {
        "select": "id,sender_id,recipient_id,status,created_at",
        "or": f"(sender_id.eq.{user_id},recipient_id.eq.{user_id})",
        "status": "eq.accepted",
        "order": "created_at.desc",
    })
    reqs = api.call("GET", "friend_requests", {
        "select": "id,sender_id,recipient_id,status,created_at",
        "recipient_id": f"eq.{user_id}",
        "status": "eq.pending",
        "order": "created_at.desc",
    })
    other_ids = []
    for row in rows:
        other = row["recipient_id"] if row["sender_id"] == user_id else row["sender_id"]
        other_ids.append(other)
    name_map = {}
    pending_ids = [r.get("sender_id") for r in reqs if r.get("sender_id")]
    all_ids = list(dict.fromkeys(other_ids + pending_ids))
    if all_ids:
        id_list = ",".join(all_ids)
        profiles = api.call("GET", "profiles", {
            "select": "id,username,display_name",
            "id": f"in.({id_list})",
        })
        for profile in profiles:
            name_map[profile["id"]] = profile
    friends = []
    for row in rows:
        other = row["recipient_id"] if row["sender_id"] == user_id else row["sender_id"]
        profile = name_map.get(other) or {}
        friends.append({
            "friend_id": other,
            "username": profile.get("username") or TR("بدون اسم مستخدم"),
            "display_name": profile.get("display_name") or TR("بدون اسم"),
        })
    requests_out = []
    for row in reqs:
        profile = name_map.get(row.get("sender_id")) or {}
        requests_out.append({
            **row,
            "username": profile.get("username") or TR("بدون اسم مستخدم"),
            "display_name": profile.get("display_name") or TR("بدون اسم"),
        })
    return friends, requests_out


def search_users(api, user_id, term):
    return api.call("GET", "profiles", {
        "select": "id,username,display_name",
        "or": f"(username.ilike.*{term}*,display_name.ilike.*{term}*)",
        "id": f"neq.{user_id}",
        "limit": "50",
        "order": "username.asc",
    })


def send_friend_request(api, user_id, target_id):
    existing = api.call("GET", "friend_requests", {
        "select": "id,status,sender_id,recipient_id",
        "or": (
            f"(and(sender_id.eq.{user_id},recipient_id.eq.{target_id}),"
            f"and(sender_id.eq.{target_id},recipient_id.eq.{user_id}))"
        ),
    })
    if any(x.get("status") in ("pending", "accepted") for x in existing):
        raise Exception(TR("يوجد طلب صداقة قائم أو أنكما صديقان بالفعل."))
    return api.call("POST", "friend_requests", {},
                    {"sender_id": user_id, "recipient_id": target_id,
                     "status": "pending"}, "return=representation")


def answer_friend_request(api, request_id, status):
    return api.call("PATCH", "friend_requests",
                    {"id": f"eq.{request_id}"}, {"status": status})


def remove_friend(api, request_row_id):
    return api.call("DELETE", "friend_requests", {"id": f"eq.{request_row_id}"})


def save_display_name(api, user_id, display_name):
    return api.call("PATCH", "profiles", {"id": f"eq.{user_id}"},
                    {"display_name": display_name})


def get_my_profile(api, user_id):
    rows = api.call("GET", "profiles", {
        "select": "id,username,display_name",
        "id": f"eq.{user_id}",
    })
    return rows[0] if rows else {}


# ============================================================
# الرسائل: الجماعية والخاصة
# ============================================================

def fetch_group_messages(api):
    return api.call("GET", "messages", {
        "select": "*",
        "order": "created_at.asc",
        "limit": "300",
    })


def send_group_text(api, user_id, text, reply_payload=None):
    payload = {
        "sender_id": user_id,
        "message_type": "text",
        "message_text": text,
    }
    if reply_payload:
        payload.update(reply_payload)
    return api.call("POST", "messages", {}, payload, "return=representation")


def fetch_private_messages(api, user_id, friend_id):
    expression = (
        f"(and(sender_id.eq.{user_id},recipient_id.eq.{friend_id}),"
        f"and(sender_id.eq.{friend_id},recipient_id.eq.{user_id}))"
    )
    params = {
        "select": (
            "id,sender_id,recipient_id,body,created_at,"
            "message_type,voice_storage_path,voice_duration_ms,hidden_for,"
            "file_name,file_size,file_url,file_storage,file_zipped,"
            "reply_to_id,reply_to_name,reply_to_body"
        ),
        "or": expression,
        "order": "created_at.asc",
        "limit": "300",
    }
    try:
        rows = api.call("GET", "private_messages", params)
    except Exception as exc:
        if "reply_to" in str(exc):
            params["select"] = (
                "id,sender_id,recipient_id,body,created_at,"
                "message_type,voice_storage_path,voice_duration_ms,hidden_for,"
                "file_name,file_size,file_url,file_storage,file_zipped"
            )
            rows = api.call("GET", "private_messages", params)
        else:
            raise
    return [
        row for row in (rows or [])
        if user_id not in (row.get("hidden_for") or [])
    ]


def send_private_text(api, user_id, friend_id, text, reply_payload=None):
    payload = {
        "sender_id": user_id,
        "recipient_id": friend_id,
        "body": text,
    }
    if reply_payload:
        payload.update(reply_payload)
    return api.call("POST", "private_messages", {}, payload, "return=representation")


def delete_private_for_me(api, message_id):
    return requests.post(
        f"{SUPABASE_URL}/rest/v1/rpc/delete_private_message_for_me",
        headers=api.headers(),
        json={"p_message_id": message_id},
        timeout=20,
    )


def delete_private_for_everyone(api, message_id):
    return requests.post(
        f"{SUPABASE_URL}/rest/v1/rpc/delete_private_message_for_everyone",
        headers=api.headers(),
        json={"p_message_id": message_id},
        timeout=20,
    )


def voice_message_payload(user_id, storage_path, mime, sample_rate,
                          channels, duration_ms, recipient_id=None,
                          reply_payload=None):
    payload = {
        "sender_id": user_id,
        "body": "",
        "message_type": "voice",
        "voice_storage_path": storage_path,
        "voice_mime_type": mime,
        "voice_sample_rate": sample_rate,
        "voice_channels": channels,
        "voice_duration_ms": duration_ms,
    }
    if recipient_id:
        payload["recipient_id"] = recipient_id
    if reply_payload:
        payload.update(reply_payload)
    return payload


def upload_voice_to_supabase(access_token, file_path, storage_path):
    """رفع ملف صوتي إلى bucket التطبيق (نفس آلية الويندوز)."""
    size = os.path.getsize(file_path)
    encoded = requests.utils.quote(storage_path, safe="")
    with open(file_path, "rb") as fh:
        response = requests.post(
            f"{SUPABASE_URL}/storage/v1/object/{STORAGE_BUCKET}/{encoded}",
            data=fh,
            headers={
                "apikey": SUPABASE_KEY,
                "Authorization": f"Bearer {access_token}",
                # صيغة التسجيل m4a (AAC) — يجب أن يكون MIME ضمن
                # القائمة المسموحة للمخزن وإلا يرفضه (InvalidMimeType)
                "Content-Type": "audio/mp4",
                "Content-Length": str(size),
                "x-upsert": "false",
                "User-Agent": f"StarChat-Android/{APP_VERSION}",
            },
            timeout=600,
        )
    if response.status_code not in (200, 201):
        raise Exception(f"Storage (HTTP {response.status_code}): {response.text[:200]}")
    return storage_path


def voice_download_url(storage_path):
    encoded = requests.utils.quote(storage_path, safe="")
    return f"{SUPABASE_URL}/storage/v1/object/{STORAGE_BUCKET}/{encoded}"


# ============================================================
# رفع الملفات: Catbox → Filebin → Pixeldrain (بدون wx)
# ============================================================

def upload_file_to_catbox(file_path):
    file_name = os.path.basename(file_path)
    ext = os.path.splitext(file_name)[1].lower()
    zipped = False
    if ext in CATBOX_BLOCKED_EXTS:
        import zipfile as _zip
        zip_path = tempfile.mktemp(suffix=".zip")
        with _zip.ZipFile(zip_path, "w", _zip.ZIP_DEFLATED) as zf:
            zf.write(file_path, arcname=file_name)
        upload_target = zip_path
        zipped = True
    else:
        upload_target = file_path
    try:
        with open(upload_target, "rb") as fh:
            response = requests.post(
                CATBOX_API_URL,
                data={
                    "reqtype": "fileupload",
                    "userhash": "",
                },
                files={"fileToUpload": (os.path.basename(upload_target), fh)},
                headers={"User-Agent": f"StarChat-Android/{APP_VERSION}"},
                timeout=3600,
            )
        if response.status_code != 200:
            raise Exception(f"Catbox (HTTP {response.status_code}): {response.text[:200]}")
        url = response.text.strip()
        if not url.startswith("http"):
            raise Exception(f"Catbox: {TR('رد غير متوقع')}: {url[:120]}")
        return url, zipped
    finally:
        if zipped and os.path.exists(upload_target):
            try:
                os.unlink(upload_target)
            except Exception:
                pass


def upload_file_to_filebin(file_path):
    size = os.path.getsize(file_path)
    file_name = os.path.basename(file_path)
    bin_id = f"starchat-{uuid.uuid4().hex[:12]}"
    encoded = requests.utils.quote(file_name)
    url = f"{FILEBIN_BASE_URL}/{bin_id}/{encoded}"
    with open(file_path, "rb") as fh:
        response = requests.post(
            url,
            data=fh,
            headers={
                "Content-Type": "application/octet-stream",
                "Content-Length": str(size),
                "User-Agent": f"StarChat-Android/{APP_VERSION}",
            },
            timeout=3600,
        )
    if response.status_code not in (200, 201):
        raise Exception(f"Filebin (HTTP {response.status_code}): {response.text[:200]}")
    return url


def upload_file_to_pixeldrain(file_path, api_key):
    file_name = os.path.basename(file_path)
    response = requests.put(
        f"{PIXELDRAIN_API_URL}/{requests.utils.quote(file_name)}",
        data=open(file_path, "rb").read(),
        auth=("", api_key),
        timeout=3600,
    )
    if response.status_code not in (200, 201):
        raise Exception(f"Pixeldrain (HTTP {response.status_code}): {response.text[:200]}")
    data = safe_json(response)
    file_id = (data or {}).get("id")
    if not file_id:
        raise Exception("Pixeldrain: no file id")
    return f"https://pixeldrain.com/api/file/{file_id}?download"


def upload_file_for_starchat(file_path, access_token=None):
    """سلسلة الرفع: catbox ≤200MB → filebin (أي حجم، بدون حساب) → supabase ≤40MB."""
    size = os.path.getsize(file_path)
    errors = []
    services = []
    if size <= FILE_SIZE_CATBOX_LIMIT:
        services.append(("catbox", lambda: upload_file_to_catbox(file_path)))
    services.append(("filebin", lambda: upload_file_to_filebin(file_path)))
    if access_token and size <= FILE_SIZE_SUPABASE_FALLBACK_LIMIT:
        services.append(("supabase", lambda: upload_voice_to_supabase(
            access_token,
            file_path,
            f"attachments/{int(time.time())}_{uuid.uuid4().hex[:8]}_{os.path.basename(file_path)}",
        )))
    for name, fn in services:
        try:
            result = upload_with_retries(fn)
            if name == "catbox":
                url, zipped = result
                return url, name, zipped
            return result, name, False
        except Exception as exc:
            errors.append(f"{name}: {exc}")
    raise Exception(TR("فشل الرفع عبر جميع الخدمات:\n") + "\n".join(errors))


def download_file(url, dest_path, extra_headers=None, access_token=None):
    headers = {"User-Agent": f"StarChat-Android/{APP_VERSION}"}
    if extra_headers:
        headers.update(extra_headers)
    session = requests.Session()
    response = None
    for _ in range(3):
        response = session.get(url, stream=True, timeout=180,
                               headers=headers, allow_redirects=True)
        content_type = (response.headers.get("Content-Type") or "").lower()
        if "text/html" not in content_type:
            break
        try:
            response.close()
        except Exception:
            pass
        response = None
        time.sleep(0.5)
    if response is None:
        raise Exception(TR("تعذر تنزيل الملف (أعاد الخادم صفحة وسيطة بدل الملف)."))
    with response:
        if response.status_code != 200:
            raise Exception(f"{TR('فشل التنزيل (HTTP ')}{response.status_code}).")
        with open(dest_path, "wb") as fh:
            for chunk in response.iter_content(chunk_size=64 * 1024):
                if chunk:
                    fh.write(chunk)
    return dest_path


# ============================================================
# Realtime (نفس بروتوكول نسخة الويندوز)
# ============================================================

class RealtimeClient:
    """اتصال Supabase Realtime مع إعادة اتصال تلقائي."""

    def __init__(self, access_token, topic, table, on_change, on_status=None,
                 server_filter=None):
        self.access_token = access_token
        self.topic = topic
        self.table = table
        self.on_change = on_change
        self.on_status = on_status
        self.server_filter = server_filter
        self._stop = threading.Event()
        self._thread = None
        self._ws = None

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._worker, daemon=True, name="StarChatRealtime"
        )
        self._thread.start()

    def stop(self):
        self._stop.set()
        ws = self._ws
        if ws:
            try:
                ws.close()
            except Exception:
                pass

    def update_token(self, access_token):
        self.access_token = access_token

    def _send(self, ws, payload):
        try:
            ws.send(json.dumps(payload))
        except Exception:
            pass

    def _notify(self, text):
        if self.on_status:
            try:
                self.on_status(text)
            except Exception:
                pass

    def _worker(self):
        try:
            import websocket
        except Exception:
            self._notify("Realtime: unavailable")
            return
        reconnect_delay = 2
        while not self._stop.is_set():
            ws = None
            try:
                websocket_url = (
                    f"wss://{SUPABASE_URL.replace('https://', '')}"
                    f"/realtime/v1/websocket?apikey={SUPABASE_KEY}&vsn=1.0.0"
                )
                ws = websocket.create_connection(
                    websocket_url, timeout=10,
                    origin="https://app.supabase.com",
                )
                self._ws = ws
                self._notify("Realtime: " + TR("متصل"))
                self._send(ws, {
                    "topic": "realtime",
                    "event": "access_token",
                    "payload": {"access_token": self.access_token},
                    "ref": str(uuid.uuid4()),
                })
                config_changes = [{
                    "event": "*", "schema": "public", "table": self.table
                }]
                if self.server_filter:
                    config_changes[0]["filter"] = self.server_filter
                self._send(ws, {
                    "topic": self.topic,
                    "event": "phx_join",
                    "payload": {"config": {
                        "broadcast": {"ack": False, "self": False},
                        "presence": {"key": ""},
                        "postgres_changes": config_changes,
                    }},
                    "ref": str(uuid.uuid4()),
                })
                last_heartbeat = time.time()
                while not self._stop.is_set():
                    if time.time() - last_heartbeat >= 20:
                        self._send(ws, {
                            "topic": "phoenix",
                            "event": "heartbeat",
                            "payload": {},
                            "ref": str(uuid.uuid4()),
                        })
                        last_heartbeat = time.time()
                    ws.settimeout(2)
                    raw = ws.recv()
                    if not raw:
                        raise ConnectionError("closed")
                    message = json.loads(raw)
                    event = message.get("event", "")
                    payload = message.get("payload") or {}
                    if event == "phx_reply":
                        if payload.get("status") == "error":
                            raise ConnectionError(str(payload)[:200])
                    elif event in ("postgres_changes", "INSERT"):
                        self._notify("Realtime: change")
                        try:
                            self.on_change(message)
                        except Exception:
                            pass
            except Exception as exc:
                self._notify(f"Realtime: reconnecting ({str(exc)[:60]})")
                self._stop.wait(reconnect_delay)
                reconnect_delay = min(reconnect_delay * 2, 20)
            finally:
                self._ws = None
                if ws:
                    try:
                        ws.close()
                    except Exception:
                        pass


# ============================================================
# التحديث التلقائي (نفس نظام نسخة الويندوز: مستودع + version.json)
# ============================================================

def fetch_update_manifest():
    response = requests.get(
        UPDATE_MANIFEST_URL,
        headers={"User-Agent": f"StarChat-Android/{APP_VERSION}"},
        timeout=20,
    )
    if response.status_code != 200:
        raise Exception(f"HTTP {response.status_code}")
    return response.json()


def version_tuple(version_string):
    try:
        return tuple(int(x) for x in str(version_string).split(".") if x.isdigit())
    except Exception:
        return (0,)


def check_for_update():
    """يعيد dict بمعلومات التحديث أو None إذا محدث."""
    manifest = fetch_update_manifest()
    remote = manifest.get("version")
    if not remote:
        return None
    if version_tuple(remote) > version_tuple(APP_VERSION):
        return manifest
    return None


def download_update_apk(url, dest_path):
    return download_file(url, dest_path)
