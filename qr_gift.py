"""
BABA JI DESIGNER - Discord QR Gift Bot (v8.3, Studio Piano Audio Edition)

Discord order  ->  encrypted/plain interactive gift page (GitHub Pages)
               ->  printable QR cards (front/back/sticker) posted back on Discord

Required env:  DISCORD_BOT_TOKEN, QR_ORDERS_CHANNEL_ID
Optional env:  GEMINI_API_KEY, GROQ_API_KEY, GIFT_BASE_URL,
               ADMIN_USER_IDS (comma separated Discord user ids),
               GEMINI_MODEL / GEMINI_MODELS, GROQ_MODEL / GROQ_MODELS
Optional pip:  pillow-heif (HEIC photos), arabic-reshaper + python-bidi (Urdu on cards)
"""

import os
import io
import re
import json
import math
import time
import html
import base64
import shutil
import hashlib
import secrets
import string
from functools import lru_cache
from urllib.parse import quote
from datetime import datetime, timedelta, timezone

import requests
import qrcode
from PIL import Image, ImageDraw, ImageFont, ImageOps
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

try:
    import pillow_heif
    pillow_heif.register_heif_opener()
except Exception:
    pass

try:
    import arabic_reshaper
    from bidi.algorithm import get_display
except Exception:
    arabic_reshaper = None
    get_display = None

RESAMPLE = getattr(Image, "Resampling", Image).LANCZOS

# ==========================================
# CONFIGURATION
# ==========================================
DISCORD_TOKEN = os.environ.get("DISCORD_BOT_TOKEN", "").strip()
CHANNEL_ID = os.environ.get("QR_ORDERS_CHANNEL_ID", "").strip()
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
GROQ_API_KEY = os.environ.get("GROQ_API_KEY", "").strip()
ADMIN_USER_IDS = {x.strip() for x in os.environ.get("ADMIN_USER_IDS", "").split(",") if x.strip()}


def _model_list(plural_env, single_env, defaults):
    items = [x.strip() for x in os.environ.get(plural_env, "").split(",") if x.strip()]
    one = os.environ.get(single_env, "").strip()
    if one and one not in items:
        items.insert(0, one)
    for d in defaults:
        if d not in items:
            items.append(d)
    return items


GEMINI_MODELS = _model_list("GEMINI_MODELS", "GEMINI_MODEL", ["gemini-2.5-flash", "gemini-2.0-flash"])
GROQ_MODELS = _model_list("GROQ_MODELS", "GROQ_MODEL", ["llama-3.3-70b-versatile", "llama-3.1-8b-instant"])

BASE_URL = os.environ.get("GIFT_BASE_URL", "https://tiktokAgent.github.io/auto_empires").rstrip("/")
BRAND_NAME = "BABA JI DESIGNER"
STATE_FILE = "processed_qr_orders.json"
GIFTS_DIR = "gifts"
TEMP_DIR = "tmp_qr_assets"

MAX_PHOTOS = 15
MAX_AUDIOS = 4
MAX_FILE_BYTES = 25 * 1024 * 1024
MAX_MEDIA_BYTES = 32 * 1024 * 1024
MAX_HTML_BYTES = 60 * 1024 * 1024
PBKDF2_ITERATIONS = 250000
FETCH_LIMIT = 50
KEEP_PROCESSED = 500

BASE_SONGS = [
    {"id": "1", "title": "Chahoge Tum Jaisa", "synth": "romantic1", "keys": ("song1", "chahoge")},
    {"id": "2", "title": "Bin Tere Ye Jahan", "synth": "romantic2", "keys": ("song2", "bin tere", "bin_tere", "bin-tere")},
    {"id": "3", "title": "Happy Birthday Song", "synth": "birthday", "keys": ("song3", "birthday", "bday", "salgirah")},
    {"id": "4", "title": "Royal Wedding Music", "synth": "wedding", "keys": ("song4", "wedding", "nikah", "shadi", "shaadi")},
]
SONG_EXTS = (".mp3", ".m4a", ".wav", ".ogg", ".aac", ".opus", ".flac")
AUDIO_MIME = {
    ".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".aac": "audio/aac",
    ".wav": "audio/wav", ".ogg": "audio/ogg", ".opus": "audio/ogg", ".flac": "audio/flac",
}
VIDEO_MIME = {".mp4": "video/mp4", ".mov": "video/quicktime", ".webm": "video/webm"}
IMAGE_EXTS = (".jpg", ".jpeg", ".jfif", ".png", ".webp", ".heic", ".heif", ".bmp")

HEADERS = {
    "Authorization": f"Bot {DISCORD_TOKEN}",
    "User-Agent": "DiscordBot (https://github.com/tiktokAgent/auto_empires, 8.3)",
}

THEMES = {
    "rose": {
        "bg": "#1f0815", "bg2": "#380e26", "card": "#2d0b1e",
        "accent": "#ff4d8d", "accent2": "#ffb3c6", "text": "#fff0f5", "muted": "#f4b8ce",
        "qr_fg": (136, 14, 79), "qr_bg": (255, 245, 248),
        "banner_bg": (41, 12, 29), "banner_accent": (255, 77, 141), "banner_text": (255, 240, 245),
    },
    "gold": {
        "bg": "#120e07", "bg2": "#261d0d", "card": "#1c160b",
        "accent": "#d4af37", "accent2": "#f8e7b4", "text": "#fdf8e8", "muted": "#decb98",
        "qr_fg": (115, 82, 10), "qr_bg": (255, 252, 240),
        "banner_bg": (22, 18, 10), "banner_accent": (212, 175, 55), "banner_text": (253, 248, 232),
    },
    "party": {
        "bg": "#071226", "bg2": "#102752", "card": "#0d1d3d",
        "accent": "#38bdf8", "accent2": "#a5f3fc", "text": "#f0f9ff", "muted": "#bae6fd",
        "qr_fg": (12, 74, 110), "qr_bg": (240, 249, 255),
        "banner_bg": (13, 28, 58), "banner_accent": (56, 189, 248), "banner_text": (240, 249, 255),
    },
}


# ==========================================
# HELPERS & SMART REPO SONG SCANNER
# ==========================================
def esc(value):
    return html.escape(str(value), quote=True)


def js_safe_json(obj):
    s = json.dumps(obj, ensure_ascii=False)
    return (
        s.replace("<", "\\u003c").replace(">", "\\u003e")
        .replace("&", "\\u0026").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    )


def log(msg):
    print(f"[{datetime.now(timezone.utc).strftime('%H:%M:%S')}] {msg}", flush=True)


def is_urdu_lang(lang):
    low = (lang or "").strip().lower()
    return low.startswith("ur") or "\u0627\u0631\u062f\u0648" in low


def resolve_repo_songs():
    """Detect real audio files inside songs/ (case-insensitive) and skip 404 URLs."""
    songs_dir = None
    for entry in os.listdir("."):
        if entry.lower() == "songs" and os.path.isdir(entry):
            songs_dir = entry
            break

    available = []
    if songs_dir:
        for fname in sorted(os.listdir(songs_dir)):
            full = os.path.join(songs_dir, fname)
            if os.path.isfile(full) and os.path.splitext(fname.lower())[1] in SONG_EXTS:
                available.append(fname)

    used = set()
    resolved = []
    real_count = 0

    for spec in BASE_SONGS:
        matched = None
        expected_stem = f"song{spec['id']}"
        for fname in available:
            if fname in used:
                continue
            stem = os.path.splitext(fname.lower())[0].replace(" ", "").replace("-", "").replace("_", "")
            if stem == expected_stem:
                matched = fname
                break
        if not matched:
            for fname in available:
                if fname in used:
                    continue
                low = fname.lower()
                if any(k in low for k in spec["keys"]):
                    matched = fname
                    break
        if matched:
            used.add(matched)
            real_count += 1
            url = f"{BASE_URL}/{quote(songs_dir)}/{quote(matched)}"
        else:
            url = ""
        resolved.append({"id": spec["id"], "title": spec["title"], "url": url, "synth": spec["synth"]})

    next_id = 5
    for fname in available:
        if fname in used:
            continue
        clean_title = os.path.splitext(fname)[0].replace("_", " ").replace("-", " ").strip()[:26] or f"Song {next_id}"
        resolved.append({
            "id": str(next_id),
            "title": clean_title,
            "url": f"{BASE_URL}/{quote(songs_dir)}/{quote(fname)}",
            "synth": "romantic1",
        })
        real_count += 1
        next_id += 1

    return resolved, real_count, songs_dir


REPO_SONGS, REAL_MP3_COUNT, SONGS_DIR_FOUND = resolve_repo_songs()
REPO_SONG_IDS = {s["id"] for s in REPO_SONGS}


# ==========================================
# STATE & ROOT LANDING PAGE
# ==========================================
def load_state():
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                ids = data.get("processed_ids", [])
                data["processed_ids"] = [str(x) for x in ids] if isinstance(ids, list) else []
                if not isinstance(data.get("gifts"), dict):
                    data["gifts"] = {}
                return data
        except Exception as e:
            log(f"State file read error: {e}")
    return {"processed_ids": [], "gifts": {}}


def save_state(state):
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2, ensure_ascii=False)
    os.replace(tmp, STATE_FILE)


def ensure_root_index():
    root_html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<meta name="robots" content="noindex">
<title>{esc(BRAND_NAME)} - Interactive QR Digital Gifts</title>
</head>
<body style="background:#120e07;color:#f8e7b4;font-family:sans-serif;text-align:center;padding:18vh 20px;">
  <h1 style="color:#d4af37;letter-spacing:2px;">{esc(BRAND_NAME)}</h1>
  <p style="max-width:460px;margin:14px auto;line-height:1.6;">
    Scan your personalized QR Gift Card with your phone camera to unlock your musical 3D keepsake.
  </p>
</body>
</html>"""
    with open("index.html", "w", encoding="utf-8") as f:
        f.write(root_html)
    if not os.path.exists(".nojekyll"):
        with open(".nojekyll", "w", encoding="utf-8"):
            pass


# ==========================================
# DISCORD API HELPERS
# ==========================================
def _with_retry(fn, tries=4):
    last = None
    for _ in range(tries):
        r = fn()
        if r.status_code == 429:
            try:
                wait = float(r.json().get("retry_after", 2))
            except Exception:
                wait = 2.0
            time.sleep(min(max(wait, 0.5), 20))
            last = r
            continue
        r.raise_for_status()
        return r
    if last is not None:
        last.raise_for_status()
    raise RuntimeError("Discord request failed")


def fetch_messages(limit=FETCH_LIMIT):
    url = f"https://discord.com/api/v10/channels/{CHANNEL_ID}/messages?limit={limit}"
    r = _with_retry(lambda: requests.get(url, headers=HEADERS, timeout=20))
    data = r.json()
    if not isinstance(data, list):
        raise RuntimeError(f"Unexpected Discord response: {str(data)[:200]}")
    return list(reversed(data))


def chunk_text(text, limit=1900):
    text = text or ""
    if len(text) <= limit:
        return [text]
    chunks, cur = [], ""
    for line in text.split("\n"):
        while len(line) > limit:
            if cur:
                chunks.append(cur)
                cur = ""
            chunks.append(line[:limit])
            line = line[limit:]
        if len(cur) + len(line) + 1 > limit:
            chunks.append(cur)
            cur = line
        else:
            cur = f"{cur}\n{line}" if cur else line
    if cur:
        chunks.append(cur)
    return chunks


def send_discord_message(content, files=None):
    url = f"https://discord.com/api/v10/channels/{CHANNEL_ID}/messages"
    no_pings = {"parse": []}
    chunks = chunk_text(content)
    blobs = []
    for fpath in files or []:
        with open(fpath, "rb") as fh:
            blobs.append((os.path.basename(fpath), fh.read()))
    for i, chunk in enumerate(chunks):
        if blobs and i == len(chunks) - 1:
            multipart = {f"files[{n}]": (name, data, "image/png") for n, (name, data) in enumerate(blobs)}
            payload = {"payload_json": json.dumps({"content": chunk, "allowed_mentions": no_pings})}
            _with_retry(lambda: requests.post(url, headers=HEADERS, data=payload, files=multipart, timeout=90))
        else:
            _with_retry(lambda: requests.post(url, headers=HEADERS, json={"content": chunk, "allowed_mentions": no_pings}, timeout=30))


def add_reaction(msg_id, emoji="%E2%9C%85"):
    try:
        requests.put(f"https://discord.com/api/v10/channels/{CHANNEL_ID}/messages/{msg_id}/reactions/{emoji}/@me", headers=HEADERS, timeout=10)
    except Exception:
        pass


# ==========================================
# AI LETTER GENERATOR
# ==========================================
def _clean_ai_text(txt):
    txt = (txt or "").strip()
    txt = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", txt).strip()
    if len(txt) >= 2 and txt[0] in "\"'\u201c" and txt[-1] in "\"'\u201d":
        txt = txt[1:-1].strip()
    return txt


def generate_ai_letter(name, occasion, lang="English"):
    name, occasion = name[:60], occasion[:60]
    urdu = is_urdu_lang(lang)
    prompt = (
        f"Write a deeply emotional, heartfelt 5-line keepsake gift letter in natural Urdu script for '{name}' on '{occasion}'. Output ONLY the Urdu text without quotes."
        if urdu else
        f"Write a deeply emotional, warm 5-line keepsake gift letter in English for '{name}' on '{occasion}'. Output ONLY the message without quotes."
    )
    if GEMINI_API_KEY:
        for model in GEMINI_MODELS:
            try:
                res = requests.post(
                    f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                    headers={"x-goog-api-key": GEMINI_API_KEY, "Content-Type": "application/json"},
                    json={"contents": [{"parts": [{"text": prompt}]}]},
                    timeout=25,
                )
                if res.ok:
                    txt = _clean_ai_text(res.json()["candidates"][0]["content"]["parts"][0]["text"])
                    if txt:
                        return txt[:1500]
                else:
                    log(f"Gemini {model} HTTP {res.status_code}")
            except Exception as e:
                log(f"Gemini {model} error: {e}")
    if GROQ_API_KEY:
        for model in GROQ_MODELS:
            try:
                res = requests.post(
                    "https://api.groq.com/openai/v1/chat/completions",
                    headers={"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"},
                    json={"model": model, "messages": [{"role": "user", "content": prompt}], "temperature": 0.7},
                    timeout=25,
                )
                if res.ok:
                    txt = _clean_ai_text(res.json()["choices"][0]["message"]["content"])
                    if txt:
                        return txt[:1500]
                else:
                    log(f"Groq {model} HTTP {res.status_code}")
            except Exception as e:
                log(f"Groq {model} error: {e}")
    if urdu:
        return (
            f"\u067e\u06cc\u0627\u0631\u06d2 {name}\u060c\n"
            f"{occasion} \u06a9\u06d2 \u0627\u0633 \u062e\u0648\u0628\u0635\u0648\u0631\u062a \u0645\u0648\u0642\u0639 \u067e\u0631 \u062f\u0644 \u06a9\u06cc \u06af\u06c1\u0631\u0627\u0626\u06cc\u0648\u06ba \u0633\u06d2 \u062f\u0639\u0627 \u06c1\u06d2 \u06a9\u06c1 \u0622\u067e \u06a9\u06cc \u0632\u0646\u062f\u06af\u06cc \u06c1\u0645\u06cc\u0634\u06c1 \u0645\u062d\u0628\u062a\u060c "
            f"\u062e\u0648\u0634\u06cc\u0648\u06ba \u0627\u0648\u0631 \u0645\u0633\u06a9\u0631\u0627\u06c1\u0679\u0648\u06ba \u0633\u06d2 \u0645\u06c1\u06a9\u062a\u06cc \u0631\u06c1\u06d2\u06d4 \u0622\u067e \u0645\u06cc\u0631\u06cc \u0632\u0646\u062f\u06af\u06cc \u06a9\u0627 \u0633\u0628 \u0633\u06d2 \u0642\u06cc\u0645\u062a\u06cc \u062d\u0635\u06c1 \u06c1\u06cc\u06ba\u06d4"
        )
    return f"Dear {name},\nOn your special {occasion}, I want you to know how truly precious you are to me. You bring warmth, joy, and light into every single day. Wishing you endless happiness always!"


# ==========================================
# OCCASION DETECTOR & ORDER PARSER
# ==========================================
def detect_occasion_mode(occasion_text):
    low = occasion_text.lower()
    if re.search(r"birth|bday|b-day|janam|salgirah|\u0633\u0627\u0644\u06af\u0631\u06c1", low):
        return "birthday"
    if re.search(r"\b(wedding|wed|nikah|shadi|shaadi|anniversary|anniv\w*|engagement|engage\w*|mangni|mehndi|barat|walima)\b|\u0634\u0627\u062f\u06cc|\u0646\u06a9\u0627\u062d|\u0648\u0644\u06cc\u0645\u06c1", low):
        return "wedding"
    if re.search(r"\b(eid|ramadan|ramzan|mubarak)\b|\u0639\u06cc\u062f|\u0631\u0645\u0636\u0627\u0646", low):
        return "eid"
    return "love"


def make_slug(name):
    clean = re.sub(r"[^a-zA-Z0-9]+", "-", name.lower()).strip("-") or "special-gift"
    suffix = "".join(secrets.choice(string.ascii_lowercase + string.digits) for _ in range(8))
    return f"{clean[:30].strip('-') or 'gift'}-{suffix}"


FIELD_ALIASES = {
    "name": "name", "to": "name", "client": "name",
    "occasion": "occasion", "event": "occasion", "title": "occasion",
    "theme": "theme", "pin": "pin", "passcode": "pin", "password": "pin",
    "days": "days", "expiry": "days", "valid": "days",
    "ai letter": "ai_letter", "ai": "ai_letter", "letter": "ai_letter",
    "message": "message", "msg": "message", "note": "message",
    "secret": "secret", "secret message": "secret", "hidden": "secret",
    "song": "song", "music": "song", "track": "song",
    "captions": "captions", "caption": "captions",
}
NO_PIN_VALUES = {"none", "no", "off", "nil", "skip", "open", "-", "na", "n/a"}


def parse_order(text):
    data = {
        "name": "", "occasion": "Special Surprise", "theme": "rose",
        "pin": "", "pin_error": False, "days": 45, "ai_letter": "",
        "message": "", "secret": "", "song": "", "captions": [],
    }
    last_multi = None
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("```"):
            continue
        field, v = None, ""
        if ":" in line:
            key, val = line.split(":", 1)
            k = re.sub(r"\s+", " ", re.sub(r"[*_`>#]", "", key)).strip().lower()
            field = FIELD_ALIASES.get(k)
            v = val.strip().strip("*`").strip()
        if field is None:
            if last_multi in ("message", "secret"):
                data[last_multi] = (data[last_multi] + "\n" + line).strip()
            continue
        last_multi = field if field in ("message", "secret") else None
        if field == "name":
            data["name"] = v[:60]
        elif field == "occasion" and v:
            data["occasion"] = v[:60]
        elif field == "theme":
            t = v.lower()
            data["theme"] = "gold" if ("gold" in t or "royal" in t) else ("party" if ("party" in t or "blue" in t) else "rose")
        elif field == "pin":
            if not v or v.lower() in NO_PIN_VALUES:
                data["pin"] = ""
            else:
                digits = re.sub(r"\D", "", v)
                if 4 <= len(digits) <= 8:
                    data["pin"] = digits
                else:
                    data["pin_error"] = True
        elif field == "days":
            nums = re.sub(r"\D", "", v)
            if nums:
                data["days"] = max(1, min(365, int(nums)))
        elif field == "ai_letter":
            data["ai_letter"] = v
        elif field == "message":
            data["message"] = v
        elif field == "secret":
            data["secret"] = v
        elif field == "song":
            m = re.search(r"\d+", v)
            if m and m.group() in REPO_SONG_IDS:
                data["song"] = m.group()
        elif field == "captions":
            data["captions"] = [c.strip()[:80] for c in v.split("|") if c.strip()][:MAX_PHOTOS]
    data["message"] = data["message"][:1500]
    data["secret"] = data["secret"][:500]
    return data


# ==========================================
# MEDIA PROCESSING & ENCRYPTION
# ==========================================
def prepare_photo(raw_bytes):
    img = ImageOps.exif_transpose(Image.open(io.BytesIO(raw_bytes)))
    if img.mode in ("RGBA", "LA", "P"):
        img = img.convert("RGBA")
        bg = Image.new("RGB", img.size, (255, 255, 255))
        bg.paste(img, mask=img.split()[-1])
        img = bg
    else:
        img = img.convert("RGB")
    img.thumbnail((1100, 1100), RESAMPLE)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=82, optimize=True)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def download_and_prepare_media(attachments):
    photos, audios, video, notes, media_bytes = [], [], "", [], 0
    for att in attachments:
        fname = att.get("filename") or "file"
        ext = os.path.splitext(fname.lower())[1]
        ctype = (att.get("content_type") or "").lower()
        url = att.get("url", "")
        size = att.get("size", 0) or 0
        if not url:
            continue
        is_img = ext in IMAGE_EXTS or ctype.startswith("image/")
        is_aud = ext in AUDIO_MIME or ctype.startswith("audio/")
        is_vid = ext in VIDEO_MIME or ctype.startswith("video/")
        if not (is_img or is_aud or is_vid):
            continue
        if size > MAX_FILE_BYTES:
            notes.append(f"`{fname}` 25MB se bari hai, skip ho gayi.")
            continue
        if is_img and len(photos) >= MAX_PHOTOS:
            notes.append(f"`{fname}` skip: sirf {MAX_PHOTOS} photos allowed hain.")
            continue
        if is_aud and not is_img and len(audios) >= MAX_AUDIOS:
            notes.append(f"`{fname}` skip: sirf {MAX_AUDIOS} songs allowed hain.")
            continue
        if is_vid and not is_img and not is_aud and video:
            notes.append(f"`{fname}` skip: sirf 1 video allowed hai.")
            continue
        try:
            resp = requests.get(url, timeout=60)
            resp.raise_for_status()
            raw = resp.content
        except Exception as e:
            notes.append(f"`{fname}` download nahi ho saki.")
            log(f"Download failed {fname}: {e}")
            continue
        if len(raw) > MAX_FILE_BYTES:
            notes.append(f"`{fname}` 25MB se bari hai, skip ho gayi.")
            continue
        if is_img:
            try:
                photos.append(prepare_photo(raw))
            except Exception as e:
                notes.append(f"`{fname}` photo padh nahi saka (format support nahi).")
                log(f"Photo failed {fname}: {e}")
        elif is_aud:
            if media_bytes + len(raw) > MAX_MEDIA_BYTES:
                notes.append(f"`{fname}` skip: total audio/video size limit poori ho gayi.")
                continue
            media_bytes += len(raw)
            mime = AUDIO_MIME.get(ext) or (ctype if ctype.startswith("audio/") else "audio/mpeg")
            title = os.path.splitext(fname)[0][:26] or "Custom Song"
            audios.append({"title": title, "src": f"data:{mime};base64," + base64.b64encode(raw).decode("ascii")})
        elif is_vid:
            if media_bytes + len(raw) > MAX_MEDIA_BYTES:
                notes.append(f"`{fname}` skip: total audio/video size limit poori ho gayi.")
                continue
            media_bytes += len(raw)
            mime = VIDEO_MIME.get(ext) or (ctype if ctype.startswith("video/") else "video/mp4")
            video = f"data:{mime};base64," + base64.b64encode(raw).decode("ascii")
            if ext == ".mov":
                notes.append("Note: iPhone .mov video kuch Android/Chrome par na chale, .mp4 behtar hai.")
    return photos, audios, video, notes


def encrypt_payload(payload_obj, pin):
    raw_json = json.dumps(payload_obj, ensure_ascii=False).encode("utf-8")
    salt, iv = os.urandom(16), os.urandom(12)
    key = hashlib.pbkdf2_hmac("sha256", pin.encode("utf-8"), salt, PBKDF2_ITERATIONS, dklen=32)
    ct = AESGCM(key).encrypt(iv, raw_json, None)
    return {
        "encrypted": True, "iter": PBKDF2_ITERATIONS,
        "salt": base64.b64encode(salt).decode("ascii"),
        "iv": base64.b64encode(iv).decode("ascii"),
        "data": base64.b64encode(ct).decode("ascii"),
    }


# ==========================================
# QR CODE & PRINTABLE GIFT CARDS
# ==========================================
FONT_REGULAR = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
    "DejaVuSans.ttf", "arial.ttf",
]
FONT_BOLD = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
    "DejaVuSans-Bold.ttf", "arialbd.ttf",
]


@lru_cache(maxsize=64)
def get_font(size, bold=False):
    for path in (FONT_BOLD if bold else FONT_REGULAR):
        try:
            return ImageFont.truetype(path, size)
        except Exception:
            continue
    try:
        return ImageFont.load_default(size)
    except Exception:
        return ImageFont.load_default()


def shape_text(text):
    if arabic_reshaper and get_display and re.search(r"[\u0600-\u06FF]", text):
        try:
            return get_display(arabic_reshaper.reshape(text))
        except Exception:
            return text
    return text


def fit_font(draw, text, max_w, start, bold=False, min_size=18):
    size = start
    while size > min_size:
        f = get_font(size, bold)
        try:
            if draw.textlength(text, font=f) <= max_w:
                return f
        except Exception:
            return f
        size -= 2
    return get_font(min_size, bold)


def draw_center(draw, xy, text, fill, font):
    try:
        draw.text(xy, text, fill=fill, font=font, anchor="mm")
    except Exception:
        w = draw.textlength(text, font=font) if hasattr(draw, "textlength") else len(text) * 10
        draw.text((xy[0] - w / 2, xy[1] - 12), text, fill=fill, font=font)


def draw_heart(draw, cx, cy, size, fill):
    pts = []
    for deg in range(0, 360, 4):
        t = math.radians(deg)
        x = 16 * math.sin(t) ** 3
        y = 13 * math.cos(t) - 5 * math.cos(2 * t) - 2 * math.cos(3 * t) - math.cos(4 * t)
        pts.append((cx + x * size / 34.0, cy - y * size / 34.0))
    draw.polygon(pts, fill=fill)


def generate_qr_pack(gift_url, recipient, occasion, theme_key, has_pin, slug, gift_folder):
    os.makedirs(TEMP_DIR, exist_ok=True)
    os.makedirs(gift_folder, exist_ok=True)
    th = THEMES[theme_key]
    qr = qrcode.QRCode(version=None, error_correction=qrcode.constants.ERROR_CORRECT_H, box_size=14, border=3)
    qr.add_data(gift_url)
    qr.make(fit=True)
    qr_img = qr.make_image(fill_color=th["qr_fg"], back_color=th["qr_bg"]).convert("RGBA")
    qw = qr_img.size[0]
    br, cx, cy = int(qw * 0.10), qw // 2, qr_img.size[1] // 2
    dq = ImageDraw.Draw(qr_img)
    dq.ellipse((cx - br - 6, cy - br - 6, cx + br + 6, cy + br + 6), fill=th["qr_bg"])
    dq.ellipse((cx - br, cy - br, cx + br, cy + br), fill=th["banner_accent"])
    draw_heart(dq, cx, cy, br * 1.15, th["qr_bg"])
    sticker_path = os.path.join(TEMP_DIR, f"{slug}_qr_sticker.png")
    qr_img.save(sticker_path, "PNG")

    W, H = 1080, 1350
    front = Image.new("RGB", (W, H), th["banner_bg"])
    df = ImageDraw.Draw(front)
    df.rectangle((36, 36, W - 36, H - 36), outline=th["banner_accent"], width=6)
    df.rectangle((54, 54, W - 54, H - 54), outline=th["banner_accent"], width=2)
    occ_txt, rec_txt = shape_text(occasion.upper()), shape_text(f"For: {recipient}")
    draw_center(df, (W // 2, 130), occ_txt, th["banner_accent"], fit_font(df, occ_txt, W - 200, 36))
    draw_center(df, (W // 2, 200), rec_txt, th["banner_text"], fit_font(df, rec_txt, W - 200, 54, bold=True))
    qr_resized = qr_img.resize((680, 680), RESAMPLE)
    qx, qy = (W - 720) // 2, 285
    df.rounded_rectangle((qx, qy, qx + 720, qy + 720), radius=32, fill=th["qr_bg"])
    front.paste(qr_resized, (qx + 20, qy + 20), qr_resized)
    f_foot, f_small = get_font(30, True), get_font(26, False)
    draw_center(df, (W // 2, 1085), "Scan with Phone Camera to Open", th["banner_text"], f_foot)
    draw_center(df, (W // 2, 1145), "Protected with Private Passcode" if has_pin else "Instant Interactive Keepsake", th["banner_accent"], f_small)
    draw_center(df, (W // 2, 1245), BRAND_NAME, th["banner_text"], f_small)
    front_path = os.path.join(TEMP_DIR, f"{slug}_front_card.png")
    front.save(front_path, "PNG")
    front.save(os.path.join(gift_folder, "qr_card.png"), "PNG")

    back = Image.new("RGB", (W, H), th["banner_bg"])
    db = ImageDraw.Draw(back)
    db.rectangle((36, 36, W - 36, H - 36), outline=th["banner_accent"], width=6)
    title = "HOW TO UNLOCK YOUR GIFT"
    draw_center(db, (W // 2, 170), title, th["banner_accent"], fit_font(db, title, W - 160, 54, bold=True))
    steps = [
        "1. Open your phone camera & scan the QR code",
        "2. Enter your secret passcode on the lock screen" if has_pin else "2. Tap the link to open your surprise",
        "3. Select your song, pop balloons & enjoy!",
    ]
    y = 310
    for st in steps:
        draw_center(db, (W // 2, y), st, th["banner_text"], fit_font(db, st, W - 160, 36))
        y += 75
    db.rounded_rectangle((180, 580, W - 180, 770), radius=24, fill=th["qr_bg"], outline=th["banner_accent"], width=4)
    draw_center(db, (W // 2, 625), "SECRET PASSCODE" if has_pin else "NO PASSCODE NEEDED", th["qr_fg"], f_small)
    if has_pin:
        db.line((260, 715, W - 260, 715), fill=th["qr_fg"], width=4)
    to_txt, occ2 = shape_text(f"To: {recipient}"), shape_text(f"Occasion: {occasion}")
    draw_center(db, (W // 2, 920), to_txt, th["banner_text"], fit_font(db, to_txt, W - 200, 54, bold=True))
    draw_center(db, (W // 2, 995), occ2, th["banner_accent"], fit_font(db, occ2, W - 200, 36))
    draw_center(db, (W // 2, 1230), f"Crafted by {BRAND_NAME}", th["banner_text"], f_small)
    back_path = os.path.join(TEMP_DIR, f"{slug}_back_card.png")
    back.save(back_path, "PNG")
    return [front_path, back_path, sticker_path]


# ==========================================
# GIFT PAGE TEMPLATE (Studio Warm Piano WAV Engine)
# ==========================================
GIFT_TEMPLATE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<meta name="robots" content="noindex, nofollow">
<title>%%TITLE%%</title>
<style>
  :root { %%CSS_VARS%% }
  * { box-sizing: border-box; margin: 0; padding: 0; -webkit-tap-highlight-color: transparent; }
  body {
    font-family: 'Segoe UI', Tahoma, Geneva, Verdana, 'Noto Naskh Arabic', 'Noto Nastaliq Urdu', sans-serif;
    background: radial-gradient(circle at top, var(--bg2), var(--bg) 80%);
    background-attachment: fixed; color: var(--text); min-height: 100vh; min-height: 100dvh;
    display: flex; flex-direction: column; align-items: center; padding: 12px; overflow-x: hidden;
  }
  .particles { position: fixed; inset: 0; pointer-events: none; overflow: hidden; z-index: 0; }
  .particle { position: absolute; bottom: -24px; color: var(--accent); opacity: 0.4; animation: floatUp linear infinite; }
  @keyframes floatUp { 0% { transform: translateY(0) scale(0.8); opacity: 0; } 20% { opacity: 0.5; } 100% { transform: translateY(-108vh) scale(1.3); opacity: 0; } }
  .music-dock {
    position: relative; z-index: 20; width: 100%; max-width: 460px;
    background: rgba(18, 10, 22, 0.94); border: 1.5px solid var(--accent);
    border-radius: 20px; padding: 10px 12px; margin-bottom: 12px; box-shadow: 0 10px 25px rgba(0,0,0,0.55);
  }
  .music-header { display: flex; align-items: center; justify-content: space-between; gap: 8px; font-size: 12px; color: var(--accent2); margin-bottom: 8px; font-weight: 700; }
  .music-header span { text-align: left; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .song-grid { display: grid; grid-template-columns: repeat(2, 1fr); gap: 6px; }
  .song-btn {
    background: rgba(255,255,255,0.08); color: var(--text); border: 1px solid rgba(255,255,255,0.22);
    padding: 8px; border-radius: 12px; font-size: 11.5px; font-weight: 600; cursor: pointer;
    white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  }
  .song-btn.active { background: linear-gradient(135deg, var(--accent), var(--accent2)); color: #09090b; font-weight: 800; border-color: transparent; }
  .btn-pulse { animation: pulseGlow 1.1s infinite; background: linear-gradient(135deg, var(--accent), var(--accent2)) !important; color: #09090b !important; font-weight: 800 !important; }
  @keyframes pulseGlow { 0%, 100% { box-shadow: 0 0 0 0 rgba(255,255,255,0.55); } 50% { box-shadow: 0 0 0 7px rgba(255,255,255,0); } }
  .stage-card {
    position: relative; z-index: 2; width: 100%; max-width: 460px; min-height: 490px;
    background: rgba(22, 12, 24, 0.88); -webkit-backdrop-filter: blur(14px); backdrop-filter: blur(14px);
    border: 1.5px solid var(--accent); border-radius: 28px; padding: 22px 16px;
    box-shadow: 0 24px 60px rgba(0,0,0,0.75); text-align: center;
    display: flex; flex-direction: column; align-items: center; justify-content: center;
    animation: popIn 0.5s cubic-bezier(.18,.89,.32,1.28);
  }
  @keyframes popIn { from { opacity: 0; transform: scale(0.92) translateY(16px); } to { opacity: 1; transform: scale(1) translateY(0); } }
  .step-tag { font-size: 11px; letter-spacing: 2px; text-transform: uppercase; color: var(--accent2); border: 1px solid var(--accent); padding: 4px 14px; border-radius: 999px; margin-bottom: 10px; }
  h1 { font-size: 24px; color: var(--accent); margin-bottom: 6px; }
  h2 { font-size: 20px; color: var(--accent2); margin-bottom: 8px; }
  .sub { color: var(--muted); font-size: 13.5px; margin-bottom: 14px; line-height: 1.5; }
  .btn {
    background: linear-gradient(135deg, var(--accent), var(--accent2)); color: #09090b; font-weight: 800;
    border: none; padding: 12px 24px; border-radius: 999px; font-size: 14.5px; cursor: pointer;
    margin-top: 12px; box-shadow: 0 8px 24px rgba(0,0,0,0.45); text-decoration: none; display: inline-block;
  }
  .btn:active { transform: scale(0.95); }
  .btn-sm { padding: 7px 14px; font-size: 12.5px; margin-top: 8px; }
  .heart-lock { font-size: 56px; margin-bottom: 6px; animation: heartbeat 1.6s infinite; }
  @keyframes heartbeat { 0%, 100% { transform: scale(1); } 30% { transform: scale(1.15); } 60% { transform: scale(1.05); } }
  .pin-dots { display: flex; gap: 8px; justify-content: center; margin: 10px 0 16px; flex-wrap: wrap; }
  .pin-box { width: 40px; height: 46px; border-radius: 12px; border: 2px solid var(--accent); background: rgba(0,0,0,0.4); font-size: 22px; font-weight: 800; color: var(--accent2); display: flex; align-items: center; justify-content: center; }
  .keypad { display: grid; grid-template-columns: repeat(3, 68px); gap: 10px; justify-content: center; }
  .key-btn { height: 52px; border-radius: 16px; border: 1px solid rgba(255,255,255,0.2); background: rgba(255,255,255,0.07); color: var(--text); font-size: 20px; font-weight: 700; cursor: pointer; }
  .key-btn:active { background: var(--accent); color: #000; }
  .coconut-scene { position: relative; width: 230px; height: 210px; margin: 6px auto; display: flex; flex-direction: column; align-items: center; justify-content: flex-end; }
  .duck-hero { font-size: 84px; z-index: 2; animation: duckBounce 1.4s ease-in-out infinite; filter: drop-shadow(0 10px 15px rgba(0,0,0,0.5)); }
  .mini-cake { font-size: 44px; margin-top: -22px; z-index: 3; animation: candleFlicker 0.6s infinite alternate; }
  .coconut-shell { width: 185px; height: 64px; background: linear-gradient(180deg, var(--accent), var(--card)); border: 3px solid var(--accent2); border-radius: 0 0 95px 95px; margin-top: -14px; box-shadow: 0 12px 25px rgba(0,0,0,0.6); }
  @keyframes duckBounce { 0%, 100% { transform: translateY(0) rotate(-3deg); } 50% { transform: translateY(-12px) rotate(3deg); } }
  .balloon-grid { display: grid; grid-template-columns: repeat(2, 120px); gap: 16px; margin: 14px 0; }
  .balloon-slot { height: 115px; display: flex; align-items: center; justify-content: center; cursor: pointer; }
  .balloon { width: 76px; height: 92px; border-radius: 50% 50% 48% 48%; display: flex; align-items: center; justify-content: center; font-size: 28px; box-shadow: inset -8px -10px 18px rgba(0,0,0,0.35), 0 10px 20px rgba(0,0,0,0.4); animation: sway 2.2s ease-in-out infinite; position: relative; }
  .balloon::after { content: "\25BC"; position: absolute; bottom: -13px; font-size: 12px; color: inherit; }
  @keyframes sway { 0%, 100% { transform: translateY(0) rotate(-4deg); } 50% { transform: translateY(-8px) rotate(4deg); } }
  .revealed-word { font-size: 23px; font-weight: 800; color: var(--accent2); animation: popIn 0.4s ease; }
  .cake-box { margin: 14px 0; }
  .flame { font-size: 42px; display: block; animation: candleFlicker 0.35s infinite alternate; transition: opacity 0.5s, transform 0.5s; }
  .flame.blown { opacity: 0; transform: translateY(-20px) scale(0.2); }
  .flame.glowing { transform: scale(1.45); filter: drop-shadow(0 0 20px gold); }
  @keyframes candleFlicker { from { transform: scale(1) rotate(-3deg); } to { transform: scale(1.12) rotate(3deg); } }
  .big-cake { font-size: 90px; line-height: 1; }
  .bouquet-wrap { position: relative; width: 100%; height: 265px; display: flex; align-items: center; justify-content: center; margin: 8px 0; }
  .bouquet-center { font-size: 108px; animation: heartbeat 2.4s infinite; }
  .love-chip { position: absolute; background: rgba(255,255,255,0.94); color: #1f0815; font-size: 11px; font-weight: 700; padding: 6px 11px; border-radius: 999px; box-shadow: 0 6px 16px rgba(0,0,0,0.35); }
  .photo-stage { width: 100%; max-width: 330px; background: #fff; color: #18181b; padding: 10px 10px 14px; border-radius: 20px; box-shadow: 0 18px 40px rgba(0,0,0,0.65); cursor: pointer; margin: 6px auto; }
  .photo-stage img { width: 100%; height: 260px; object-fit: cover; border-radius: 14px; display: block; }
  .polaroid-cap { margin-top: 8px; font-size: 14.5px; font-weight: 800; color: #9d174d; overflow-wrap: anywhere; }
  .photo-nav { display: flex; gap: 10px; justify-content: center; margin-top: 6px; }
  .thumb-strip { display: grid; grid-template-columns: repeat(5, 1fr); gap: 6px; width: 100%; margin-top: 12px; }
  .thumb-item { width: 100%; aspect-ratio: 1 / 1; object-fit: cover; border-radius: 10px; border: 2px solid transparent; cursor: pointer; opacity: 0.7; }
  .thumb-item.active { border-color: var(--accent); opacity: 1; transform: scale(1.05); }
  .envelope-card { width: 260px; height: 170px; background: linear-gradient(135deg, #fce7f3, #fbcfe8); border: 3px solid #d4af37; border-radius: 18px; display: flex; flex-direction: column; align-items: center; justify-content: center; cursor: pointer; box-shadow: 0 15px 35px rgba(0,0,0,0.5); margin: 16px auto; animation: sway 2.5s infinite; }
  .letter-sheet { width: 100%; background: #fffbeb; color: #1c1917; border: 2px solid #d4af37; border-radius: 18px; padding: 18px 15px; font-size: 16px; line-height: 1.85; text-align: start; box-shadow: 0 14px 35px rgba(0,0,0,0.5); white-space: pre-wrap; min-height: 170px; overflow-wrap: anywhere; }
  .gift-tap-box { font-size: 94px; cursor: pointer; user-select: none; margin: 14px 0; }
  .tap-badge { display: inline-block; background: var(--accent); color: #000; font-weight: 800; padding: 4px 14px; border-radius: 999px; font-size: 13px; }
  .secret-final { background: rgba(0,0,0,0.45); border: 1.5px solid var(--accent); border-radius: 16px; padding: 14px; margin-top: 12px; color: var(--accent2); font-size: 15.5px; line-height: 1.7; text-align: start; white-space: pre-wrap; overflow-wrap: anywhere; }
  video { width: 100%; border-radius: 14px; margin-top: 10px; border: 1px solid var(--accent); }
  .hidden { display: none !important; }
  .err { color: #ff6b6b; font-size: 13px; margin-top: 8px; min-height: 16px; }
</style>
</head>
<body>
<div class="particles" id="particles"></div>

<div class="music-dock hidden" id="musicDock">
  <div class="music-header">
    <span id="nowPlayingLabel">&#127925; Select a Song</span>
    <button class="song-btn" style="padding:5px 12px;flex-shrink:0;" onclick="toggleMusic()" id="playPauseBtn">&#9654; Play</button>
  </div>
  <div class="song-grid" id="songGrid"></div>
  <audio id="bgMusicPlayer" loop preload="auto" playsinline></audio>
</div>

<div class="stage-card hidden" id="stepStart" style="margin-top:30px;">
  <div class="heart-lock">&#127873;&#128150;</div>
  <h2>A Surprise For %%RECIPIENT%%</h2>
  <p class="sub">Turn your sound on and tap below</p>
  <button class="btn" onclick="startExperience()">Open My Gift &#127873;</button>
</div>

<div class="stage-card" id="stepLock" style="margin-top:30px;">
  <div class="heart-lock">&#128272;&#128150;</div>
  <h2>Enter Passcode</h2>
  <p class="sub">Unlock your musical 3D surprise for %%RECIPIENT%%</p>
  <div class="pin-dots" id="pinDots"></div>
  <div class="keypad" id="keypad"></div>
  <div class="err" id="errMsg"></div>
</div>

<div class="stage-card hidden" id="step1">
  <div class="step-tag">&#10024; Special Surprise</div>
  <div class="coconut-scene">
    <div class="duck-hero">%%HERO_EMOJI%%</div>
    <div class="mini-cake">%%HERO_PROP%%</div>
    <div class="coconut-shell"></div>
  </div>
  <h1>%%OCCASION%%,<br>%%RECIPIENT%%! &#127881;</h1>
  <p class="sub">Are you excited for what's next?</p>
  <button class="btn" onclick="goStep(2)">Yes, Show Me! &#128150;</button>
</div>

<div class="stage-card hidden" id="step2">
  <div class="step-tag" id="balloonCount">0 / 4 Popped</div>
  <h2>Pop all 4 balloons &#127880;</h2>
  <p class="sub">Tap each balloon to reveal a hidden message</p>
  <div class="balloon-grid" id="balloonGrid"></div>
  <button class="btn hidden" id="btnAfterBalloons" onclick="goStep(3)">Continue &rarr;</button>
</div>

<div class="stage-card hidden" id="step3">
  <div class="step-tag">%%STEP3_TAG%%</div>
  <h2>%%STEP3_TITLE%%</h2>
  <div class="cake-box">
    <span class="flame" id="candleFlame">%%STEP3_ICON%%</span>
    <div class="big-cake">%%STEP3_BASE%%</div>
  </div>
  <p class="sub" id="candleSub">%%STEP3_SUB%%</p>
  <button class="btn" id="blowBtn" onclick="completeStep3()">%%STEP3_BTN%%</button>
  <button class="btn hidden" id="btnAfterCandle" onclick="goStep(4)">Next Surprise &rarr;</button>
</div>

<div class="stage-card hidden" id="step4">
  <div class="step-tag">Just For You</div>
  <h2>Your Rose Bouquet &#127801;</h2>
  <div class="bouquet-wrap">
    <div class="bouquet-center">&#128144;</div>
    <div class="love-chip" style="top:14px;left:10px;">Forever yours &#129293;</div>
    <div class="love-chip" style="top:18px;right:8px;">You make my world bright &#10024;</div>
    <div class="love-chip" style="top:120px;left:2px;">You are my sunshine &#9728;&#65039;</div>
    <div class="love-chip" style="bottom:32px;left:14px;">Lucky to have you &#129402;</div>
    <div class="love-chip" style="bottom:25px;right:10px;">My favorite person &#128149;</div>
  </div>
  <button class="btn" onclick="goStep(5)">Continue &rarr;</button>
</div>

<div class="stage-card hidden" id="step5">
  <div class="step-tag" id="photoCounter">Photo 1</div>
  <h2>Some Sweet Moments &#128248;</h2>
  <div class="photo-stage" id="photoStage" onclick="nextPhoto()">
    <img id="activePhotoImg" alt="Memory">
    <div class="polaroid-cap" id="activePhotoCap" dir="auto"></div>
  </div>
  <div class="photo-nav" id="photoNavBtns">
    <button class="btn btn-sm" onclick="prevPhoto()">&#9664; Prev</button>
    <button class="btn btn-sm" onclick="nextPhoto()">Next &#9654;</button>
  </div>
  <div class="thumb-strip" id="thumbStrip"></div>
  <div id="videoHolder"></div>
  <button class="btn" onclick="goStep(6)">Open My Letter &#128140;</button>
</div>

<div class="stage-card hidden" id="step6">
  <div class="step-tag">From My Heart</div>
  <h2>A Message For You &#128140;</h2>
  <div class="envelope-card" id="envelopeCover" onclick="openTypewriterLetter()">
    <div style="font-size:52px;">&#9993;&#65039;</div>
    <strong style="color:#9d174d;margin-top:8px;">Tap to Open Envelope</strong>
  </div>
  <div class="letter-sheet hidden" id="letterSheet" %%LETTER_DIR%%></div>
  <button class="btn hidden" id="btnAfterLetter" onclick="goStep(7)">One Last Surprise &rarr;</button>
</div>

<div class="stage-card hidden" id="step7">
  <div class="step-tag">Final Keepsake</div>
  <h2>One Last Thing... &#127873;</h2>
  <p class="sub" id="tapPrompt">Tap the gift box 3 times to unlock!</p>
  <div class="tap-badge" id="tapCounter">0 / 3 Taps</div>
  <div class="gift-tap-box" id="giftTapBox" onclick="tapGiftBox()">&#127873;</div>
  <div class="hidden" id="finalRevealBox">
    <div style="font-size:62px;">%%FINAL_TRIO%%</div>
    <h2 style="margin-top:8px;">Lots of love for you &#10084;&#65039;</h2>
    <div class="secret-final hidden" id="secretFinalText" dir="auto"></div>
    <div style="display:flex;gap:10px;justify-content:center;flex-wrap:wrap;">
      <button class="btn" onclick="replayAll()">&#8635; Replay</button>
      <a class="btn" href="qr_card.png" download="%%SLUG%%_qr_card.png">&#11015; Save QR Card</a>
    </div>
    <div style="margin-top:12px;font-size:11px;color:var(--muted);">Crafted with love by %%BRAND%%</div>
  </div>
</div>

<script>
const EXPIRY = new Date(%%EXPIRY_JSON%%);
const PAYLOAD = %%PAYLOAD_JSON%%;
const REPO_SONGS = %%REPO_SONGS_JSON%%;
const OCCASION_MODE = %%MODE_JSON%%;
const STEP3_DONE_TEXT = %%STEP3_DONE_JSON%%;
const STEP3_SUB_TEXT = %%STEP3_SUB_JSON%%;
const PIN_LEN = %%PIN_LEN%%;

let GIFT_DATA = null;
let enteredPin = "";
let unlocking = false;
const $ = (id) => document.getElementById(id);

(function () {
  const box = $("particles");
  const icons = ["\u2665", "\u2726", "\u2728", "\uD83C\uDF38"];
  for (let i = 0; i < 18; i++) {
    const el = document.createElement("div");
    el.className = "particle";
    el.textContent = icons[i % icons.length];
    el.style.left = Math.random() * 100 + "%";
    el.style.fontSize = (13 + Math.random() * 14) + "px";
    el.style.animationDuration = (7 + Math.random() * 8) + "s";
    el.style.animationDelay = (Math.random() * 4) + "s";
    box.appendChild(el);
  }
})();

// ==========================================
// STUDIO AUDIO ENGINE (Real MP3 -> Blob/URL, Warm Piano+Pad+Reverb WAV fallback)
// ==========================================
let fxCtx = null;
let isPlaying = false;
let modeIsWarm = false;
let pendingAutoPlay = false;
let currentSongObj = null;
let activeSongToken = 0;
const warmUrlCache = {};
const blobUrlCache = {};
const DEFAULT_SYNTH = OCCASION_MODE === "birthday" ? "birthday" : (OCCASION_MODE === "wedding" ? "wedding" : "romantic1");

function ensureFxAudio() {
  try {
    if (!fxCtx) {
      const AC = window.AudioContext || window.webkitAudioContext;
      if (!AC) return false;
      fxCtx = new AC();
    }
    if (fxCtx.state === "suspended") fxCtx.resume();
    return true;
  } catch (e) { return false; }
}

function dataUriToBlobUrl(uri) {
  if (!uri || !uri.startsWith("data:")) return uri;
  if (blobUrlCache[uri]) return blobUrlCache[uri];
  try {
    const comma = uri.indexOf(",");
    const header = uri.slice(5, comma);
    const mime = header.split(";")[0] || "audio/mpeg";
    const bin = atob(uri.slice(comma + 1));
    const bytes = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
    const u = URL.createObjectURL(new Blob([bytes], { type: mime }));
    blobUrlCache[uri] = u;
    return u;
  } catch (e) { return uri; }
}

function midiFreq(m) { return 440 * Math.pow(2, (m - 69) / 12); }

function buildWarmWavUrl(type) {
  if (warmUrlCache[type]) return warmUrlCache[type];
  const SR = 22050;
  let bpm = 75, beats = 16;
  const chords = [], pads = [], mel = [], arp = [];

  if (type === "romantic1") {
    // Am7 -> Fmaj7 -> Cmaj7 -> G6 (lush ballad piano + soft strings)
    bpm = 75; beats = 16;
    chords.push([0,45,3.9],[4,41,3.9],[8,48,3.9],[12,43,3.9]);
    pads.push([0,[57,60,64,67],4.0],[4,[53,57,60,64],4.0],[8,[55,60,64,67],4.0],[12,[55,59,62,64],4.0]);
    [[57,64,69,67,64,72,71,69],[53,60,65,64,60,69,67,64],[48,55,64,67,64,71,67,64],[43,55,59,62,64,62,59,55]]
      .forEach((bar, b) => bar.forEach((n, j) => arp.push([b * 4 + j * 0.5, n, 1.8])));
    mel.push(
      [0,76,1.8],[1.5,74,0.8],[2,72,1.8],[3.5,71,0.7],
      [4,69,2.2],[6,72,1.2],[7,74,1.2],
      [8,76,1.8],[9.5,79,1.2],[10.5,76,0.7],[11,74,1.2],
      [12,74,1.8],[13.5,72,0.8],[14,71,1.2],[15,72,1.2]
    );
  } else if (type === "romantic2") {
    // Fmaj7 -> Dm7 -> Bbmaj7 -> C (warm dreamy ballad)
    bpm = 80; beats = 16;
    chords.push([0,53,3.9],[4,50,3.9],[8,46,3.9],[12,48,3.9]);
    pads.push([0,[53,57,60,64],4.0],[4,[50,53,57,60],4.0],[8,[53,58,62],4.0],[12,[55,60,64],4.0]);
    [[53,60,64,69,64,60,65,64],[50,57,60,65,60,62,57,53],[46,53,58,62,65,62,58,53],[48,55,60,64,67,64,60,55]]
      .forEach((bar, b) => bar.forEach((n, j) => arp.push([b * 4 + j * 0.5, n, 1.7])));
    mel.push(
      [0,77,1.8],[1.5,76,0.7],[2,72,1.8],[3.5,74,0.7],
      [4,72,1.8],[5.5,69,0.7],[6,65,1.8],[7.5,67,0.7],
      [8,69,1.2],[9,70,1.2],[10,72,1.8],[11.5,69,0.7],
      [12,67,1.8],[13.5,69,0.7],[14,72,1.2],[15,64,1.2]
    );
  } else if (type === "birthday") {
    // Classic warm music-box Happy Birthday in F major
    bpm = 108; beats = 24.5;
    chords.push([1,53,2.9],[4,48,2.9],[7,48,2.9],[10,53,2.9],[13,53,1.9],[15,46,0.95],[16,48,0.95],[17,46,1.95],[19,53,1.9],[21,48,0.95],[22,53,2.4]);
    pads.push([1,[53,57,60],3.0],[4,[52,55,60],3.0],[7,[52,55,60],3.0],[10,[53,57,60],3.0],[13,[53,57,60],2.0],[15,[53,58,62],1.0],[16,[52,55,60],1.0],[17,[50,53,58],2.0],[19,[53,57,60],2.0],[21,[52,55,60],1.0],[22,[53,57,60],2.4]);
    [[1,[57,60,65]],[2,[60,65,69]],[4,[55,60,64]],[5,[60,64,67]],[7,[55,60,64]],[8,[60,64,67]],[10,[57,60,65]],[11,[60,65,69]],[13,[57,60,65]],[15,[58,62,65]],[16,[55,60,64]],[17,[58,62,65]],[19,[57,60,65]],[21,[55,60,64]],[22,[57,60,65]]]
      .forEach(([b, ns]) => ns.forEach((n, j) => arp.push([b + j * 0.28, n, 1.3])));
    mel.push(
      [0,72,0.72],[0.75,72,0.25],[1,74,0.98],[2,72,0.98],[3,77,0.98],[4,76,1.9],
      [6,72,0.72],[6.75,72,0.25],[7,74,0.98],[8,72,0.98],[9,79,0.98],[10,77,1.9],
      [12,72,0.72],[12.75,72,0.25],[13,84,0.98],[14,81,0.98],[15,77,0.98],[16,76,0.98],[17,74,0.95],
      [18,82,0.72],[18.75,82,0.25],[19,81,0.98],[20,77,0.98],[21,79,0.98],[22,77,2.3]
    );
  } else {
    // Royal Wedding harp & strings in G major
    bpm = 72; beats = 16;
    chords.push([0,55,3.9],[4,54,3.9],[8,52,3.9],[12,48,3.9]);
    pads.push([0,[55,59,62],4.0],[4,[54,57,62],4.0],[8,[52,55,59,62],4.0],[12,[48,55,60,64],4.0]);
    [[55,59,62,67,71,67,62,59],[54,57,62,66,69,66,62,57],[52,55,59,64,67,64,59,55],[48,55,60,64,67,64,60,55]]
      .forEach((bar, b) => bar.forEach((n, j) => arp.push([b * 4 + j * 0.5, n, 2.0])));
    mel.push(
      [0,74,2.0],[2,71,1.6],[3.5,74,0.6],
      [4,74,1.6],[5.5,71,0.6],[6,69,2.0],
      [8,71,1.6],[9.5,74,0.6],[10,76,1.6],[11.5,74,0.6],
      [12,72,1.6],[13.5,71,0.6],[14,69,1.1],[15,67,1.1]
    );
  }

  const spb = 60 / bpm;
  const N = Math.floor(beats * spb * SR);
  const dry = new Float32Array(N);

  const addTone = (startB, midi, durB, amp, kind) => {
    const f = midiFreq(midi);
    const w = 2 * Math.PI * f;
    const s0 = Math.floor(startB * spb * SR);
    const len = Math.floor(durB * spb * SR);
    const att = kind === "pad" ? 0.45 : (kind === "bass" ? 0.025 : 0.008);
    const rel = kind === "pad" ? 0.65 : 0.03;
    const d1 = kind === "piano" ? 2.0 : (kind === "arp" ? 2.7 : (kind === "bell" ? 2.2 : 1.1));
    for (let k = 0; k < len; k++) {
      const t = k / SR;
      let env = 1.0;
      if (t < att) env = t / att;
      const rem = (len - k) / SR;
      if (rem < rel) env *= Math.max(0, rem / rel);
      let v = 0;
      if (kind === "pad") {
        v = 0.55 * Math.sin(w * t) + 0.45 * Math.sin(w * 1.0028 * t);
      } else if (kind === "bass") {
        const e = Math.exp(-t * d1);
        v = e * (0.58 * Math.sin(w * t) + 0.34 * Math.sin(2 * w * t) + 0.08 * Math.sin(3 * w * t));
      } else if (kind === "bell") {
        v = 0.62 * Math.exp(-t * d1) * Math.sin(w * t)
          + 0.27 * Math.exp(-t * 4.2) * Math.sin(2 * w * t)
          + 0.11 * Math.exp(-t * 7.5) * Math.sin(3 * w * t);
      } else {
        v = 0.66 * Math.exp(-t * d1) * (0.6 * Math.sin(w * t) + 0.4 * Math.sin(w * 1.0016 * t))
          + 0.25 * Math.exp(-t * (d1 * 1.9)) * Math.sin(2 * w * t)
          + 0.09 * Math.exp(-t * (d1 * 3.1)) * Math.sin(3 * w * t);
      }
      let idx = (s0 + k) % N;
      if (idx < 0) idx += N;
      dry[idx] += v * env * amp;
    }
  };

  chords.forEach(([b, m, d]) => addTone(b, m, d, 0.20, "bass"));
  pads.forEach(([b, ns, d]) => ns.forEach((m) => addTone(b, m, d, 0.055, "pad")));
  arp.forEach(([b, m, d]) => addTone(b, m, d, 0.10, type === "wedding" ? "bell" : "arp"));
  mel.forEach(([b, m, d]) => addTone(b, m, d, 0.28, type === "birthday" ? "bell" : "piano"));

  // Circular damped multi-tap hall reverb
  const wet = new Float32Array(N);
  const taps = [[0.113, 0.30], [0.179, 0.24], [0.263, 0.18], [0.373, 0.12]];
  for (let t = 0; t < taps.length; t++) {
    const d = Math.floor(taps[t][0] * SR);
    const g = taps[t][1];
    let lp = 0;
    for (let i = 0; i < N; i++) {
      const prev = i >= d ? dry[i - d] : dry[i - d + N];
      lp = lp * 0.62 + prev * 0.38;
      wet[i] += lp * g;
    }
  }

  let peak = 0;
  for (let i = 0; i < N; i++) {
    const val = Math.abs(dry[i] * 0.78 + wet[i] * 0.45);
    if (val > peak) peak = val;
  }
  const norm = peak > 0 ? 0.88 / peak : 1;
  const satDiv = Math.tanh(1.1);

  const buf = new ArrayBuffer(44 + N * 2);
  const dv = new DataView(buf);
  const wStr = (off, str) => { for (let i = 0; i < str.length; i++) dv.setUint8(off + i, str.charCodeAt(i)); };
  wStr(0, "RIFF");
  dv.setUint32(4, 36 + N * 2, true);
  wStr(8, "WAVE");
  wStr(12, "fmt ");
  dv.setUint32(16, 16, true);
  dv.setUint16(20, 1, true);
  dv.setUint16(22, 1, true);
  dv.setUint32(24, SR, true);
  dv.setUint32(28, SR * 2, true);
  dv.setUint16(32, 2, true);
  dv.setUint16(34, 16, true);
  wStr(36, "data");
  dv.setUint32(40, N * 2, true);
  for (let i = 0; i < N; i++) {
    const mixed = (dry[i] * 0.78 + wet[i] * 0.45) * norm;
    const warm = Math.tanh(mixed * 1.1) / satDiv;
    dv.setInt16(44 + i * 2, Math.max(-32767, Math.min(32767, Math.round(warm * 32767))), true);
  }
  const blobUrl = URL.createObjectURL(new Blob([buf], { type: "audio/wav" }));
  warmUrlCache[type] = blobUrl;
  return blobUrl;
}

function setMusicUI(playing, title, needsTap) {
  $("nowPlayingLabel").textContent = playing ? ("\uD83C\uDFB6 Playing: " + title) : ("\uD83C\uDFB5 " + (title || "Select a Song"));
  const btn = $("playPauseBtn");
  btn.textContent = playing ? "\u23F8 Pause" : "\u25B6 Play";
  btn.classList.toggle("btn-pulse", !!needsTap);
}

function tryPlayPlayer(songObj, myToken, allowFallback) {
  const player = $("bgMusicPlayer");
  player.volume = 1.0;
  const pr = player.play();
  if (pr && pr.then) {
    pr.then(() => {
      if (myToken !== activeSongToken) return;
      isPlaying = true;
      pendingAutoPlay = false;
      setMusicUI(true, songObj.title, false);
    }).catch((err) => {
      if (myToken !== activeSongToken) return;
      if (err && err.name === "AbortError") return;
      if (err && err.name === "NotAllowedError") {
        isPlaying = false;
        pendingAutoPlay = true;
        setMusicUI(false, "Tap anywhere or Play for music", true);
      } else if (allowFallback && !modeIsWarm) {
        playWarmFallback(songObj, myToken);
      } else {
        isPlaying = false;
        setMusicUI(false, "Tap Play to start music", true);
      }
    });
  }
}

function playWarmFallback(songObj, myToken) {
  if (myToken !== activeSongToken) return;
  modeIsWarm = true;
  const player = $("bgMusicPlayer");
  try {
    player.src = buildWarmWavUrl(songObj.synth || DEFAULT_SYNTH);
    player.load();
    tryPlayPlayer(songObj, myToken, false);
  } catch (e) {
    isPlaying = false;
    setMusicUI(false, "Audio unavailable", false);
  }
}

function startSong(songObj, btnEl, fromUserClick) {
  const myToken = ++activeSongToken;
  currentSongObj = songObj;
  if (fromUserClick) pendingAutoPlay = false;
  document.querySelectorAll("#songGrid .song-btn").forEach((b) => b.classList.remove("active"));
  if (btnEl) btnEl.classList.add("active");
  const player = $("bgMusicPlayer");
  player.pause();
  isPlaying = false;
  const rawSrc = songObj.src || songObj.url || "";
  if (!rawSrc) {
    playWarmFallback(songObj, myToken);
    return;
  }
  modeIsWarm = false;
  player.src = rawSrc.startsWith("data:") ? dataUriToBlobUrl(rawSrc) : rawSrc;
  player.load();
  tryPlayPlayer(songObj, myToken, true);
}

$("bgMusicPlayer").addEventListener("error", () => {
  if (currentSongObj && !modeIsWarm) playWarmFallback(currentSongObj, activeSongToken);
});

function toggleMusic() {
  ensureFxAudio();
  pendingAutoPlay = false;
  if (!currentSongObj) {
    const first = document.querySelector("#songGrid .song-btn");
    if (first) first.click();
    return;
  }
  const player = $("bgMusicPlayer");
  if (isPlaying) {
    player.pause();
    isPlaying = false;
    setMusicUI(false, currentSongObj.title + " (paused)", false);
  } else if (!player.src) {
    startSong(currentSongObj, document.querySelector("#songGrid .song-btn.active"), true);
  } else {
    tryPlayPlayer(currentSongObj, activeSongToken, !modeIsWarm);
  }
}

document.addEventListener("pointerdown", (e) => {
  if (!pendingAutoPlay || !currentSongObj || isPlaying) return;
  if (e.target && e.target.closest && (e.target.closest("#playPauseBtn") || e.target.closest(".song-btn"))) return;
  pendingAutoPlay = false;
  tryPlayPlayer(currentSongObj, activeSongToken, !modeIsWarm);
}, true);

function playFx(type) {
  try {
    if (!ensureFxAudio()) return;
    const now = fxCtx.currentTime;
    const notes = type === "pop" ? [660, 990] : [523.25, 659.25, 783.99, 1046.5];
    notes.forEach((f, i) => {
      const osc = fxCtx.createOscillator();
      const g = fxCtx.createGain();
      osc.type = "sine";
      osc.frequency.setValueAtTime(f, now + i * 0.075);
      g.gain.setValueAtTime(0.0005, now + i * 0.075);
      g.gain.exponentialRampToValueAtTime(0.065, now + i * 0.075 + 0.015);
      g.gain.exponentialRampToValueAtTime(0.0001, now + i * 0.075 + 0.28);
      osc.connect(g);
      g.connect(fxCtx.destination);
      osc.start(now + i * 0.075);
      osc.stop(now + i * 0.075 + 0.3);
    });
  } catch (e) {}
}

function setupSongSelector(customAudios, defaultSongId) {
  const grid = $("songGrid");
  $("musicDock").classList.remove("hidden");
  grid.innerHTML = "";
  const songs = [];
  (customAudios || []).forEach((a, idx) => songs.push({ id: "c" + idx, title: a.title, src: a.src, synth: DEFAULT_SYNTH }));
  REPO_SONGS.forEach((s) => songs.push(s));
  const effectiveDefault = defaultSongId || ((customAudios && customAudios.length) ? "c0" : "1");
  let targetSong = songs[0], targetBtn = null;
  songs.forEach((s, idx) => {
    const btn = document.createElement("button");
    btn.className = "song-btn";
    btn.textContent = "\uD83C\uDFB5 " + s.title;
    btn.onclick = () => { ensureFxAudio(); startSong(s, btn, true); };
    grid.appendChild(btn);
    if (idx === 0) targetBtn = btn;
    if (String(s.id) === String(effectiveDefault)) { targetSong = s; targetBtn = btn; }
  });
  if (targetSong && targetBtn) startSong(targetSong, targetBtn, false);
}

// ==========================================
// PIN KEYPAD & DECRYPTION
// ==========================================
function renderKeypad() {
  const dots = $("pinDots");
  dots.innerHTML = "";
  for (let i = 0; i < PIN_LEN; i++) {
    const d = document.createElement("div");
    d.className = "pin-box";
    d.textContent = enteredPin[i] ? "\u2022" : "";
    dots.appendChild(d);
  }
}

(function buildKeypad() {
  if (!PIN_LEN) return;
  renderKeypad();
  const pad = $("keypad");
  ["1","2","3","4","5","6","7","8","9","\u232B","0","\u2713"].forEach((k) => {
    const btn = document.createElement("button");
    btn.className = "key-btn";
    btn.textContent = k;
    btn.onclick = () => {
      ensureFxAudio();
      if (unlocking) return;
      if (k === "\u232B") {
        enteredPin = enteredPin.slice(0, -1);
        renderKeypad();
      } else if (k === "\u2713") {
        if (enteredPin.length === PIN_LEN) tryUnlock();
        else $("errMsg").textContent = "Please enter all " + PIN_LEN + " digits.";
      } else if (enteredPin.length < PIN_LEN) {
        enteredPin += k;
        renderKeypad();
        if (enteredPin.length === PIN_LEN) tryUnlock();
      }
    };
    pad.appendChild(btn);
  });
})();

function b64ToBytes(b64) {
  const bin = atob(b64);
  const arr = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) arr[i] = bin.charCodeAt(i);
  return arr;
}

async function tryUnlock() {
  if (unlocking) return;
  unlocking = true;
  const err = $("errMsg");
  err.textContent = "Checking...";
  try {
    if (!window.crypto || !window.crypto.subtle) throw new Error("nocrypto");
    const salt = b64ToBytes(PAYLOAD.salt), iv = b64ToBytes(PAYLOAD.iv), cipher = b64ToBytes(PAYLOAD.data);
    const keyMat = await crypto.subtle.importKey("raw", new TextEncoder().encode(enteredPin), "PBKDF2", false, ["deriveKey"]);
    const key = await crypto.subtle.deriveKey({ name: "PBKDF2", salt, iterations: PAYLOAD.iter || 100000, hash: "SHA-256" }, keyMat, { name: "AES-GCM", length: 256 }, false, ["decrypt"]);
    const plain = await crypto.subtle.decrypt({ name: "AES-GCM", iv }, key, cipher);
    GIFT_DATA = JSON.parse(new TextDecoder().decode(plain));
    err.textContent = "";
    unlocking = false;
    startExperience();
  } catch (e) {
    err.textContent = (e && e.message === "nocrypto") ? "Please open this link in a modern browser (HTTPS)." : "Wrong passcode! Try again.";
    enteredPin = "";
    renderKeypad();
    unlocking = false;
  }
}

// ==========================================
// EXPERIENCE FLOW
// ==========================================
let experienceStarted = false;
function startExperience() {
  if (experienceStarted) return;
  experienceStarted = true;
  ensureFxAudio();
  setupSongSelector(GIFT_DATA.audios || [], GIFT_DATA.song || "");
  setupPhotos();
  resetExperience();
  goStep(1, true);
}
function replayAll() { resetExperience(); goStep(1); }
function resetExperience() {
  setupBalloons(); resetStep3(); resetLetter(); resetGiftBox();
  if (GIFT_DATA && (GIFT_DATA.photos || []).length) showPhoto(0);
}
function goStep(num, silent) {
  document.querySelectorAll(".stage-card").forEach((c) => c.classList.add("hidden"));
  document.querySelectorAll("video").forEach((v) => { try { v.pause(); } catch (e) {} });
  $("step" + num).classList.remove("hidden");
  if (num !== 3) stopMic();
  if (!silent) playFx("sparkle");
  if (num === 3 && OCCASION_MODE === "birthday") startMicCandleListener();
  window.scrollTo(0, 0);
}

let poppedCount = 0;
function setupBalloons() {
  poppedCount = 0;
  $("balloonCount").textContent = "0 / 4 Popped";
  $("btnAfterBalloons").classList.add("hidden");
  const grid = $("balloonGrid");
  grid.innerHTML = "";
  [{ word: "You", color: "#38bdf8" }, { word: "are", color: "#fb7185" }, { word: "so", color: "#34d399" }, { word: "special \uD83D\uDC96", color: "#c084fc" }].forEach((it) => {
    const slot = document.createElement("div");
    slot.className = "balloon-slot";
    const b = document.createElement("div");
    b.className = "balloon";
    b.style.background = it.color; b.style.color = it.color; b.textContent = "\uD83C\uDF88";
    slot.appendChild(b);
    slot.onclick = () => {
      if (slot.dataset.done) return;
      slot.dataset.done = "1";
      playFx("pop");
      slot.innerHTML = "";
      const w = document.createElement("div");
      w.className = "revealed-word"; w.textContent = it.word;
      slot.appendChild(w);
      poppedCount++;
      $("balloonCount").textContent = poppedCount + " / 4 Popped";
      if (poppedCount === 4) $("btnAfterBalloons").classList.remove("hidden");
    };
    grid.appendChild(slot);
  });
}

let step3Done = false, micStream = null, micTimer = null, micCtx = null;
function resetStep3() {
  step3Done = false; stopMic();
  $("candleFlame").classList.remove("blown", "glowing");
  $("candleSub").textContent = STEP3_SUB_TEXT;
  $("blowBtn").classList.remove("hidden");
  $("btnAfterCandle").classList.add("hidden");
}
function completeStep3() {
  if (step3Done) return;
  step3Done = true; stopMic(); playFx("sparkle");
  $("candleFlame").classList.add(OCCASION_MODE === "birthday" ? "blown" : "glowing");
  $("candleSub").textContent = STEP3_DONE_TEXT;
  $("blowBtn").classList.add("hidden");
  $("btnAfterCandle").classList.remove("hidden");
}
function stopMic() {
  if (micTimer) { clearInterval(micTimer); micTimer = null; }
  if (micStream) { micStream.getTracks().forEach((t) => t.stop()); micStream = null; }
  if (micCtx) { try { micCtx.close(); } catch (e) {} micCtx = null; }
  try { $("bgMusicPlayer").volume = 1.0; } catch (e) {}
}
function startMicCandleListener() {
  if (step3Done || micTimer || micStream || !navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) return;
  navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: false } }).then((stream) => {
    if (step3Done || $("step3").classList.contains("hidden")) { stream.getTracks().forEach((t) => t.stop()); return; }
    micStream = stream;
    try { $("bgMusicPlayer").volume = 0.25; } catch (e) {}
    const AC = window.AudioContext || window.webkitAudioContext;
    micCtx = new AC();
    if (micCtx.state === "suspended") { try { micCtx.resume(); } catch (e) {} }
    const analyser = micCtx.createAnalyser();
    analyser.fftSize = 512;
    micCtx.createMediaStreamSource(stream).connect(analyser);
    const data = new Uint8Array(analyser.frequencyBinCount);
    let loud = 0;
    micTimer = setInterval(() => {
      analyser.getByteFrequencyData(data);
      let sum = 0;
      for (let i = 1; i < 40; i++) sum += data[i];
      loud = sum / 39 > 110 ? loud + 1 : 0;
      if (loud >= 4) completeStep3();
    }, 120);
  }).catch(() => {});
}

let photoIdx = 0;
function setupPhotos() {
  const photos = (GIFT_DATA && GIFT_DATA.photos) || [];
  const holder = $("videoHolder"); holder.innerHTML = "";
  if (GIFT_DATA && GIFT_DATA.video) {
    const v = document.createElement("video");
    v.controls = true; v.setAttribute("playsinline", "");
    v.src = GIFT_DATA.video.startsWith("data:") ? dataUriToBlobUrl(GIFT_DATA.video) : GIFT_DATA.video;
    let resumeMusic = false;
    v.onplay = () => { if (isPlaying) { resumeMusic = true; toggleMusic(); } };
    const afterVideo = () => { if (resumeMusic) { resumeMusic = false; if (!isPlaying) toggleMusic(); } };
    v.onpause = afterVideo; v.onended = afterVideo;
    holder.appendChild(v);
  }
  const strip = $("thumbStrip"); strip.innerHTML = "";
  if (!photos.length) {
    $("photoStage").classList.add("hidden");
    $("photoNavBtns").classList.add("hidden");
    strip.classList.add("hidden");
    $("photoCounter").textContent = GIFT_DATA && GIFT_DATA.video ? "Video" : "Memories";
    return;
  }
  $("photoStage").classList.remove("hidden");
  if (photos.length <= 1) {
    $("photoNavBtns").classList.add("hidden"); strip.classList.add("hidden");
  } else {
    $("photoNavBtns").classList.remove("hidden"); strip.classList.remove("hidden");
    photos.forEach((src, i) => {
      const img = document.createElement("img");
      img.src = src; img.className = "thumb-item"; img.alt = "Photo " + (i + 1);
      img.onclick = () => { playFx("pop"); showPhoto(i); };
      strip.appendChild(img);
    });
  }
  photoIdx = 0; showPhoto(0);
}
function showPhoto(i) {
  const photos = (GIFT_DATA && GIFT_DATA.photos) || [];
  const caps = (GIFT_DATA && GIFT_DATA.captions) || [];
  if (!photos.length) return;
  photoIdx = (i + photos.length) % photos.length;
  $("activePhotoImg").src = photos[photoIdx];
  $("activePhotoCap").textContent = caps[photoIdx] || ((GIFT_DATA.occasion || "") + " \u2728");
  $("photoCounter").textContent = "Photo " + (photoIdx + 1) + " of " + photos.length;
  document.querySelectorAll(".thumb-item").forEach((el, idx) => el.classList.toggle("active", idx === photoIdx));
}
function nextPhoto() { if (GIFT_DATA && (GIFT_DATA.photos || []).length > 1) { playFx("pop"); showPhoto(photoIdx + 1); } }
function prevPhoto() { if (GIFT_DATA && (GIFT_DATA.photos || []).length > 1) { playFx("pop"); showPhoto(photoIdx - 1); } }

let letterOpened = false, letterTimer = null;
function resetLetter() {
  letterOpened = false;
  if (letterTimer) { clearInterval(letterTimer); letterTimer = null; }
  $("envelopeCover").classList.remove("hidden");
  $("letterSheet").classList.add("hidden"); $("letterSheet").textContent = "";
  $("btnAfterLetter").classList.add("hidden");
}
function openTypewriterLetter() {
  if (letterOpened) return;
  letterOpened = true; playFx("sparkle");
  $("envelopeCover").classList.add("hidden");
  const sheet = $("letterSheet");
  sheet.classList.remove("hidden"); sheet.textContent = "";
  const chars = Array.from((GIFT_DATA && GIFT_DATA.letter) || "");
  if (!chars.length) { $("btnAfterLetter").classList.remove("hidden"); return; }
  let idx = 0;
  letterTimer = setInterval(() => {
    sheet.textContent += chars[idx] || "";
    idx++;
    if (idx >= chars.length) { clearInterval(letterTimer); letterTimer = null; $("btnAfterLetter").classList.remove("hidden"); }
  }, 28);
}

let giftTaps = 0;
function resetGiftBox() {
  giftTaps = 0;
  $("giftTapBox").classList.remove("hidden");
  $("tapCounter").classList.remove("hidden"); $("tapCounter").textContent = "0 / 3 Taps";
  $("tapPrompt").classList.remove("hidden");
  $("finalRevealBox").classList.add("hidden");
  $("secretFinalText").classList.add("hidden"); $("secretFinalText").textContent = "";
}
function tapGiftBox() {
  if (giftTaps >= 3) return;
  giftTaps++; playFx("pop");
  $("tapCounter").textContent = giftTaps + " / 3 Taps";
  if (giftTaps >= 3) {
    playFx("sparkle");
    $("giftTapBox").classList.add("hidden"); $("tapCounter").classList.add("hidden"); $("tapPrompt").classList.add("hidden");
    $("finalRevealBox").classList.remove("hidden");
    if (GIFT_DATA && GIFT_DATA.secret) {
      const sec = $("secretFinalText"); sec.classList.remove("hidden");
      sec.textContent = "\uD83D\uDD10 Secret Note: " + GIFT_DATA.secret;
    }
  }
}

window.addEventListener("DOMContentLoaded", () => {
  if (isNaN(EXPIRY.getTime()) || new Date() > EXPIRY) {
    $("stepStart").classList.add("hidden");
    $("stepLock").classList.remove("hidden");
    $("stepLock").innerHTML = "<h2>Link Expired</h2><p class='sub'>This keepsake link is no longer active.</p>";
    return;
  }
  if (!PAYLOAD.encrypted) {
    GIFT_DATA = PAYLOAD;
    $("stepLock").classList.add("hidden");
    $("stepStart").classList.remove("hidden");
  }
});
</script>
</body>
</html>"""


MODES = {
    "birthday": dict(hero_emoji="\U0001F425", hero_prop="\U0001F382", step3_tag="Make A Wish", step3_title="Blow the candle, {r} \U0001F56F\ufe0f", step3_icon="\U0001F525", step3_base="\U0001F382", step3_sub="Blow into your phone mic or tap below", step3_btn="\U0001F4A8 Blow Out Candle", step3_done="\u2728 Close your eyes & make a wish! \u2728", final_trio="\U0001F9F8\U0001F382\U0001F430"),
    "wedding": dict(hero_emoji="\U0001F48D", hero_prop="\U0001F49E", step3_tag="Forever Together", step3_title="Light the Love Rings, {r} \u2728", step3_icon="\u2728", step3_base="\U0001F48D", step3_sub="Tap below to bless this beautiful bond", step3_btn="\U0001F496 Illuminate Our Bond", step3_done="\u2728 May your journey together always shine! \u2728", final_trio="\U0001F48D\U0001F490\U0001F54A\ufe0f"),
    "eid": dict(hero_emoji="\U0001F319", hero_prop="\u2728", step3_tag="Eid Mubarak", step3_title="Light the Eid Lantern, {r} \U0001F3EE", step3_icon="\u2728", step3_base="\U0001F3EE", step3_sub="Tap below to illuminate the Eid lantern", step3_btn="\u2728 Light Eid Lantern", step3_done="\U0001F319 Eid Mubarak! May peace & joy fill your home! \U0001F319", final_trio="\U0001F319\U0001F54C\u2728"),
    "love": dict(hero_emoji="\U0001F9F8", hero_prop="\U0001F496", step3_tag="From The Heart", step3_title="Light Up My Heart, {r} \U0001F493", step3_icon="\u2728", step3_base="\U0001F49D", step3_sub="Tap below to send a spark of love", step3_btn="\U0001F496 Tap to Light Up", step3_done="\u2728 You make every single moment magical! \u2728", final_trio="\U0001F9F8\U0001F496\U0001F339"),
}


def build_gift_html(slug, recipient, occasion, theme_key, expiry_iso, payload_obj, is_urdu, mode, pin_len):
    th, m, r_html = THEMES[theme_key], MODES.get(mode, MODES["love"]), esc(recipient)
    css_vars = " ".join([f"--bg: {th['bg']};", f"--bg2: {th['bg2']};", f"--card: {th['card']};", f"--accent: {th['accent']};", f"--accent2: {th['accent2']};", f"--text: {th['text']};", f"--muted: {th['muted']};"])
    values = {
        "TITLE": esc(f"{recipient} - {occasion}"), "CSS_VARS": css_vars,
        "RECIPIENT": r_html, "OCCASION": esc(occasion),
        "HERO_EMOJI": m["hero_emoji"], "HERO_PROP": m["hero_prop"],
        "STEP3_TAG": esc(m["step3_tag"]), "STEP3_TITLE": m["step3_title"].replace("{r}", r_html),
        "STEP3_ICON": m["step3_icon"], "STEP3_BASE": m["step3_base"],
        "STEP3_SUB": esc(m["step3_sub"]), "STEP3_BTN": esc(m["step3_btn"]),
        "FINAL_TRIO": m["final_trio"], "LETTER_DIR": 'dir="rtl"' if is_urdu else 'dir="auto"',
        "SLUG": esc(slug), "BRAND": esc(BRAND_NAME),
        "EXPIRY_JSON": js_safe_json(expiry_iso), "PAYLOAD_JSON": js_safe_json(payload_obj),
        "REPO_SONGS_JSON": js_safe_json(REPO_SONGS), "MODE_JSON": js_safe_json(mode),
        "STEP3_DONE_JSON": js_safe_json(m["step3_done"]), "STEP3_SUB_JSON": js_safe_json(m["step3_sub"]),
        "PIN_LEN": str(int(pin_len)),
    }
    return re.sub(r"%%([A-Z0-9_]+)%%", lambda mo: values.get(mo.group(1), mo.group(0)), GIFT_TEMPLATE)


# ==========================================
# ADMIN COMMANDS
# ==========================================
def _expiry_of(info):
    try:
        exp = datetime.fromisoformat(info["expires_at"])
        return exp if exp.tzinfo else exp.replace(tzinfo=timezone.utc)
    except Exception:
        return datetime.now(timezone.utc)


def _patch_expiry_in_html(slug, new_iso):
    path = os.path.join(GIFTS_DIR, os.path.basename(slug), "index.html")
    if not os.path.exists(path):
        return False
    with open(path, "r", encoding="utf-8") as f:
        content = f.read()
    new_content, n = re.subn(r'(const EXPIRY = new Date\()"[^"]*"(\);)', lambda mo: mo.group(1) + json.dumps(new_iso) + mo.group(2), content, count=1)
    if n != 1:
        return False
    with open(path, "w", encoding="utf-8") as f:
        f.write(new_content)
    return True


def handle_admin_command(text, state, is_admin):
    parts = text.strip().split()
    if not parts:
        return False
    cmd = parts[0].lower()
    if cmd == "!help":
        songs_help = "\n".join([f"\u2022 `Song: {s['id']}` \u2192 {s['title']} ({'MP3 Linked' if s['url'] else 'Built-in Piano'})" for s in REPO_SONGS])
        send_discord_message(
            "**Auto Empires QR Gift Bot (v8.3)**\n"
            f"Send up to {MAX_PHOTOS} photos (JPG/PNG/HEIC) + optional MP3/MP4 with:\n"
            "```text\nName: Client Name\nOccasion: Happy Birthday / Happy Wedding / Eid Mubarak / Love\n"
            "Theme: Rose / Gold / Party\nPIN: 2110   (4 to 8 digits, or none)\nSong: 1\nDays: 45\n"
            "AI Letter: Urdu\nMessage: Your own letter (can be multi-line)\n"
            "Secret: Your hidden secret message here\nCaptions: Memory 1 | Memory 2\n```\n"
            f"**Songs:**\n{songs_help}\n**Admin:** `!list`, `!extend <slug> 30`, `!delete <slug>`, `!cleanup`"
        )
        return True
    if cmd not in ("!list", "!extend", "!delete", "!cleanup"):
        return False
    if not is_admin:
        send_discord_message("\u26d4 Ye command sirf admin ke liye hai.")
        return True
    gifts = state.setdefault("gifts", {})
    if cmd == "!list":
        if not gifts:
            send_discord_message("Abhi koi active QR gift maujood nahi hai.")
            return True
        now = datetime.now(timezone.utc)
        lines = ["**Active QR Gift Links:**"]
        for sl, info in gifts.items():
            rem = (_expiry_of(info) - now).days
            lines.append(f"\u2022 `{sl}` - **{info.get('name', '?')}** ({f'{rem} days left' if rem >= 0 else 'EXPIRED'}) \u2192 {BASE_URL}/gifts/{sl}/")
        send_discord_message("\n".join(lines))
        return True
    if cmd == "!extend":
        if len(parts) < 2 or parts[1] not in gifts:
            send_discord_message("\u274c Slug nahi mila. `!list` se check karein.")
            return True
        slug = parts[1]
        digits = re.sub(r"\D", "", parts[2]) if len(parts) >= 3 else ""
        add_days = max(1, min(365, int(digits))) if digits else 30
        new_exp = max(_expiry_of(gifts[slug]), datetime.now(timezone.utc)) + timedelta(days=add_days)
        if _patch_expiry_in_html(slug, new_exp.isoformat()):
            gifts[slug]["expires_at"] = new_exp.isoformat()
            send_discord_message(f"\u2705 `{slug}` mein **{add_days} din** barha diye gaye hain (New expiry: {new_exp.date()}).")
        else:
            send_discord_message(f"\u274c `{slug}` ki page file nahi mili.")
        return True
    if cmd == "!delete":
        if len(parts) < 2 or parts[1] not in gifts:
            send_discord_message("\u274c Slug nahi mila.")
            return True
        slug = parts[1]
        del gifts[slug]
        shutil.rmtree(os.path.join(GIFTS_DIR, os.path.basename(slug)), ignore_errors=True)
        send_discord_message(f"\U0001F5D1\ufe0f Gift `{slug}` delete kar diya gaya hai.")
        return True
    if cmd == "!cleanup":
        now = datetime.now(timezone.utc)
        expired = [sl for sl, info in gifts.items() if _expiry_of(info) < now]
        for sl in expired:
            del gifts[sl]
            shutil.rmtree(os.path.join(GIFTS_DIR, os.path.basename(sl)), ignore_errors=True)
        send_discord_message(f"\U0001F9F9 {len(expired)} expired gift(s) delete kar diye gaye.")
        return True
    return False


# ==========================================
# ORDER PROCESSING
# ==========================================
def process_order(content, attachments, state):
    order = parse_order(content)
    if not order["name"]:
        return False
    if order["pin_error"]:
        send_discord_message(f"\u26a0\ufe0f **{order['name']}** ke order mein PIN galat hai. 4 se 8 digits dein ya `PIN: none`.")
        return True
    photos, audios, video_b64, notes = download_and_prepare_media(attachments)
    if not photos and not video_b64:
        send_discord_message(f"\u26a0\ufe0f **{order['name']}** ke saath koi photo/video attach nahi thi (ya fail ho gayi)." + ("\n" + "\n".join(notes) if notes else ""))
        return True

    slug, mode = make_slug(order["name"]), detect_occasion_mode(order["occasion"])
    if order["message"]:
        letter = order["message"]
        is_urdu = any("\u0600" <= ch <= "\u06FF" for ch in letter)
    else:
        lang = order["ai_letter"] or "English"
        is_urdu = is_urdu_lang(lang)
        letter = generate_ai_letter(order["name"], order["occasion"], lang)

    payload_data = {
        "encrypted": False, "name": order["name"], "occasion": order["occasion"],
        "letter": letter, "secret": order["secret"], "song": order["song"],
        "photos": photos, "captions": order["captions"], "audios": audios, "video": video_b64,
    }
    final_payload = encrypt_payload(payload_data, order["pin"]) if order["pin"] else payload_data
    expiry_iso = (datetime.now(timezone.utc) + timedelta(days=order["days"])).isoformat()
    html_bytes = build_gift_html(slug, order["name"], order["occasion"], order["theme"], expiry_iso, final_payload, is_urdu, mode, len(order["pin"])).encode("utf-8")
    if len(html_bytes) > MAX_HTML_BYTES:
        send_discord_message(f"\u26a0\ufe0f **{order['name']}** ka page bohat bara hai ({len(html_bytes) // (1024*1024)}MB). Kam photos ya chota media bhejein.")
        return True

    gift_folder = os.path.join(GIFTS_DIR, slug)
    os.makedirs(gift_folder, exist_ok=True)
    with open(os.path.join(gift_folder, "index.html"), "wb") as hf:
        hf.write(html_bytes)
    gift_url = f"{BASE_URL}/gifts/{slug}/"
    card_files = generate_qr_pack(gift_url, order["name"], order["occasion"], order["theme"], bool(order["pin"]), slug, gift_folder)
    state["gifts"][slug] = {"name": order["name"], "occasion": order["occasion"], "created_at": datetime.now(timezone.utc).isoformat(), "expires_at": expiry_iso}

    pin_info = f"\U0001F510 **PIN:** `{order['pin']}`" if order["pin"] else "\U0001F513 **PIN:** None (Open Link)"
    songs_txt = " | ".join([f"{s['id']}: {s['title']}" for s in REPO_SONGS])
    reply = (
        f"\u2705 **3D Musical QR Gift Pack Ready for {order['name']}!**\n"
        f"\U0001F517 **Live Link:** {gift_url}\n"
        f"\U0001F4E5 **Direct QR Card Download:** {gift_url}qr_card.png\n"
        f"\U0001F4F8 **Photos Loaded:** `{len(photos)}` | {pin_info} | \U0001F3AD **Mode:** `{mode.title()}`\n"
        f"\U0001F3B5 **Songs:** {songs_txt}\n"
        f"\U0001F194 **Slug:** `{slug}` | \u23f3 **Valid:** {order['days']} din\n"
        f"\u2139\ufe0f Link tab chalega jab GitHub Pages deploy ho jaye (1-2 minute)."
    )
    if REAL_MP3_COUNT == 0 and not audios:
        reply += "\n\u2139\ufe0f Note: Repo ke `songs/` folder mein MP3 files nahi mili, is liye abhi built-in soft piano music chalega. Real Indian songs ke liye `songs/song1.mp3`, `song2.mp3`, `song3.mp3`, `song4.mp3` upload karein ya order ke saath MP3 attach karein."
    if notes:
        reply += "\n" + "\n".join(notes[:8])
    send_discord_message(reply, files=card_files)
    return True


def process_message(msg, state):
    author, content = msg.get("author", {}) or {}, (msg.get("content") or "").strip()
    attachments, mid = msg.get("attachments") or [], str(msg.get("id", ""))
    if content.startswith("!"):
        is_admin = (not ADMIN_USER_IDS) or (str(author.get("id", "")) in ADMIN_USER_IDS)
        if handle_admin_command(content, state, is_admin):
            add_reaction(mid)
        return True
    if not re.search(r"^\s*[*_`>#]*\s*(name|to|client)\s*[*_`>#]*\s*:", content, re.IGNORECASE | re.MULTILINE):
        return False
    done = process_order(content, attachments, state)
    if done:
        add_reaction(mid)
    return done


def main():
    if not DISCORD_TOKEN or not CHANNEL_ID:
        raise RuntimeError("Missing DISCORD_BOT_TOKEN or QR_ORDERS_CHANNEL_ID")
    log(f"Songs folder: {SONGS_DIR_FOUND or 'missing'} | Real MP3s linked: {REAL_MP3_COUNT}")
    ensure_root_index()
    os.makedirs(GIFTS_DIR, exist_ok=True)
    state = load_state()
    processed_list = list(state["processed_ids"])
    processed = set(processed_list)

    def mark(mid):
        if mid not in processed:
            processed.add(mid)
            processed_list.append(mid)

    try:
        for msg in fetch_messages():
            mid = str(msg.get("id", ""))
            if not mid or mid in processed:
                continue
            if (msg.get("author", {}) or {}).get("bot"):
                mark(mid)
                continue
            try:
                done = process_message(msg, state)
            except Exception as e:
                log(f"Message {mid} failed: {e!r}")
                try:
                    send_discord_message(f"\u274c Order process karte waqt error aa gaya: `{type(e).__name__}`")
                except Exception:
                    pass
                done = True
            if done:
                mark(mid)
            state["processed_ids"] = processed_list[-KEEP_PROCESSED:]
            save_state(state)
    finally:
        state["processed_ids"] = processed_list[-KEEP_PROCESSED:]
        save_state(state)
        if os.path.exists(TEMP_DIR):
            shutil.rmtree(TEMP_DIR, ignore_errors=True)


if __name__ == "__main__":
    main()
