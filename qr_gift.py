import os
import io
import re
import json
import base64
import random
import string
import shutil
import hashlib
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

# ==========================================
# CONFIGURATION & ENVIRONMENT VARIABLES
# ==========================================
DISCORD_TOKEN = os.environ.get("DISCORD_BOT_TOKEN", "").strip()
CHANNEL_ID = os.environ.get("QR_ORDERS_CHANNEL_ID", "").strip()
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
GROQ_API_KEY = os.environ.get("GROQ_API_KEY", "").strip()

BASE_URL = os.environ.get("GIFT_BASE_URL", "https://babajidesigner.pages.dev").rstrip("/")
BRAND_NAME = "BABA JI DESIGNER"
STATE_FILE = "processed_qr_orders.json"
GIFTS_DIR = "gifts"
TEMP_DIR = "tmp_qr_assets"

HEADERS = {
    "Authorization": f"Bot {DISCORD_TOKEN}",
    "User-Agent": "AutoEmpiresQRBot/3.0"
}

THEMES = {
    "rose": {
        "name": "Rose Romance",
        "bg": "#160610",
        "card": "#290c1d",
        "accent": "#ff4d8d",
        "accent2": "#ffb3c6",
        "text": "#fff0f5",
        "muted": "#e2a9be",
        "qr_fg": (136, 14, 79),
        "qr_bg": (255, 245, 248),
        "banner_bg": (41, 12, 29),
        "banner_accent": (255, 77, 141),
        "banner_text": (255, 240, 245),
    },
    "gold": {
        "name": "Royal Gold",
        "bg": "#0c0a06",
        "card": "#1a160d",
        "accent": "#d4af37",
        "accent2": "#f8e7b4",
        "text": "#fdf8e8",
        "muted": "#d1be8c",
        "qr_fg": (115, 82, 10),
        "qr_bg": (255, 252, 240),
        "banner_bg": (22, 18, 10),
        "banner_accent": (212, 175, 55),
        "banner_text": (253, 248, 232),
    },
    "party": {
        "name": "Midnight Party",
        "bg": "#060e1f",
        "card": "#0d1c3a",
        "accent": "#38bdf8",
        "accent2": "#a5f3fc",
        "text": "#f0f9ff",
        "muted": "#93c5fd",
        "qr_fg": (12, 74, 110),
        "qr_bg": (240, 249, 255),
        "banner_bg": (13, 28, 58),
        "banner_accent": (56, 189, 248),
        "banner_text": (240, 249, 255),
    },
}


# ==========================================
# STATE MANAGEMENT
# ==========================================
def load_state():
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    data.setdefault("processed_ids", [])
                    data.setdefault("gifts", {})
                    return data
        except Exception:
            pass
    return {"processed_ids": [], "gifts": {}}


def save_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2, ensure_ascii=False)


# ==========================================
# DISCORD API HELPERS
# ==========================================
def fetch_messages(limit=25):
    url = f"https://discord.com/api/v10/channels/{CHANNEL_ID}/messages?limit={limit}"
    r = requests.get(url, headers=HEADERS, timeout=20)
    r.raise_for_status()
    return list(reversed(r.json()))


def send_discord_message(content, files=None):
    url = f"https://discord.com/api/v10/channels/{CHANNEL_ID}/messages"
    if not files:
        r = requests.post(
            url,
            headers={**HEADERS, "Content-Type": "application/json"},
            json={"content": content},
            timeout=30,
        )
        r.raise_for_status()
        return

    multipart = {}
    opened = []
    try:
        for idx, fpath in enumerate(files):
            fh = open(fpath, "rb")
            opened.append(fh)
            multipart[f"files[{idx}]"] = (os.path.basename(fpath), fh, "image/png")
        r = requests.post(
            url,
            headers=HEADERS,
            data={"payload_json": json.dumps({"content": content})},
            files=multipart,
            timeout=60,
        )
        r.raise_for_status()
    finally:
        for fh in opened:
            fh.close()


def add_reaction(msg_id, emoji="%E2%9C%85"):
    url = f"https://discord.com/api/v10/channels/{CHANNEL_ID}/messages/{msg_id}/reactions/{emoji}/@me"
    try:
        requests.put(url, headers=HEADERS, timeout=10)
    except Exception:
        pass


# ==========================================
# AI LETTER & SECRET MESSAGE GENERATOR
# ==========================================
def generate_ai_letter(name, occasion, lang="English"):
    is_urdu = lang.lower().startswith("ur")
    if is_urdu:
        prompt = (
            f"Write a deeply emotional, poetic 4-line keepsake gift letter in natural Urdu script "
            f"for '{name}' on '{occasion}'. Output ONLY the Urdu text without quotes."
        )
    else:
        prompt = (
            f"Write a deeply emotional, warm 4-line keepsake gift letter in English "
            f"for '{name}' on '{occasion}'. Output ONLY the message without quotes."
        )

    if GEMINI_API_KEY:
        try:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.0-flash:generateContent?key={GEMINI_API_KEY}"
            res = requests.post(url, json={"contents": [{"parts": [{"text": prompt}]}]}, timeout=20)
            if res.ok:
                txt = res.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
                if txt:
                    return txt
        except Exception:
            pass

    if GROQ_API_KEY:
        try:
            res = requests.post(
                "https://api.groq.com/openai/v1/chat/completions",
                headers={"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"},
                json={
                    "model": "llama-3.3-70b-versatile",
                    "messages": [{"role": "user", "content": prompt}],
                    "temperature": 0.7,
                },
                timeout=20,
            )
            if res.ok:
                txt = res.json()["choices"][0]["message"]["content"].strip()
                if txt:
                    return txt
        except Exception:
            pass

    if is_urdu:
        return f"پیارے {name}، {occasion} کے اس حسین موقع پر دل سے دعا ہے کہ آپ کی زندگی ہمیشہ محبت، خوشیوں اور مسکراہٹوں سے روشن رہے۔"
    return f"Dear {name}, on this special {occasion}, may your life always shine with love, laughter, and unforgettable memories!"


# ==========================================
# ORDER PARSER & SLUG HELPER
# ==========================================
def make_slug(name):
    clean = re.sub(r"[^a-zA-Z0-9]+", "-", name.lower()).strip("-")
    if not clean:
        clean = "special-gift"
    suffix = "".join(random.choices(string.ascii_lowercase + string.digits, k=6))
    return f"{clean[:36]}-{suffix}"


def parse_order(text):
    data = {
        "name": "",
        "occasion": "Special Surprise",
        "theme": "gold",
        "pin": "",
        "days": 45,
        "ai_letter": "",
        "message": "",
        "secret": "",
        "song": "1",
        "captions": [],
    }
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if ":" not in line:
            continue
        key, val = line.split(":", 1)
        k = key.strip().lower()
        v = val.strip()
        if k in ("name", "to", "client"):
            data["name"] = v
        elif k in ("occasion", "event", "title"):
            data["occasion"] = v
        elif k == "theme":
            t = v.lower()
            if "rose" in t or "pink" in t:
                data["theme"] = "rose"
            elif "party" in t or "blue" in t:
                data["theme"] = "party"
            else:
                data["theme"] = "gold"
        elif k in ("pin", "passcode", "password"):
            digits = re.sub(r"\D", "", v)
            if 4 <= len(digits) <= 8:
                data["pin"] = digits
        elif k in ("days", "expiry", "valid"):
            nums = re.sub(r"\D", "", v)
            if nums:
                data["days"] = max(1, min(365, int(nums)))
        elif k in ("ai letter", "ai", "letter"):
            data["ai_letter"] = v
        elif k in ("message", "msg", "note"):
            data["message"] = v
        elif k in ("secret", "secret message", "hidden"):
            data["secret"] = v
        elif k in ("song", "music", "track"):
            data["song"] = v
        elif k in ("captions", "caption"):
            data["captions"] = [c.strip() for c in v.split("|") if c.strip()]

    return data


# ==========================================
# MEDIA PROCESSING & AES-256 ENCRYPTION
# ==========================================
def download_and_prepare_media(attachments):
    os.makedirs(TEMP_DIR, exist_ok=True)
    photos_b64 = []
    audio_list = []
    video_b64 = ""

    for att in attachments:
        fname = att.get("filename", "").lower()
        url = att.get("url", "")
        size = att.get("size", 0)
        if not url or size > 24 * 1024 * 1024:
            continue

        try:
            resp = requests.get(url, timeout=45)
            resp.raise_for_status()
            raw_bytes = resp.content
        except Exception:
            continue

        if fname.endswith((".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif")) and len(photos_b64) < 15:
            try:
                img = Image.open(io.BytesIO(raw_bytes))
                img = ImageOps.exif_transpose(img).convert("RGB")
                img.thumbnail((1280, 1280), Image.Resampling.LANCZOS)
                buf = io.BytesIO()
                img.save(buf, format="JPEG", quality=84, optimize=True)
                b64 = base64.b64encode(buf.getvalue()).decode("ascii")
                photos_b64.append(f"data:image/jpeg;base64,{b64}")
            except Exception:
                continue
        elif fname.endswith((".mp3", ".m4a", ".wav", ".ogg")) and len(audio_list) < 3:
            mime = "audio/mp4" if fname.endswith(".m4a") else "audio/mpeg"
            title = os.path.splitext(att.get("filename", "Custom Song"))[0][:28]
            audio_list.append({
                "title": title,
                "src": f"data:{mime};base64," + base64.b64encode(raw_bytes).decode("ascii")
            })
        elif fname.endswith((".mp4", ".mov", ".webm")) and not video_b64:
            video_b64 = "data:video/mp4;base64," + base64.b64encode(raw_bytes).decode("ascii")

    return photos_b64, audio_list, video_b64


def encrypt_payload(payload_obj, pin):
    raw_json = json.dumps(payload_obj, ensure_ascii=False).encode("utf-8")
    salt = os.urandom(16)
    iv = os.urandom(12)
    key = hashlib.pbkdf2_hmac("sha256", pin.encode("utf-8"), salt, 100000, dklen=32)
    aesgcm = AESGCM(key)
    ciphertext = aesgcm.encrypt(iv, raw_json, None)
    return {
        "encrypted": True,
        "salt": base64.b64encode(salt).decode("ascii"),
        "iv": base64.b64encode(iv).decode("ascii"),
        "data": base64.b64encode(ciphertext).decode("ascii"),
    }


# ==========================================
# QR CODE & PRINTABLE GIFT CARDS GENERATOR
# ==========================================
def get_font(size, bold=False):
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "arialbd.ttf" if bold else "arial.ttf",
    ]
    for path in candidates:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                pass
    return ImageFont.load_default()


def generate_qr_pack(gift_url, recipient, occasion, theme_key, has_pin, slug):
    os.makedirs(TEMP_DIR, exist_ok=True)
    th = THEMES[theme_key]

    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_H,
        box_size=14,
        border=3,
    )
    qr.add_data(gift_url)
    qr.make(fit=True)
    qr_img = qr.make_image(fill_color=th["qr_fg"], back_color=th["qr_bg"]).convert("RGBA")

    qw, qh = qr_img.size
    badge_r = int(qw * 0.11)
    cx, cy = qw // 2, qh // 2
    draw_qr = ImageDraw.Draw(qr_img)
    draw_qr.ellipse((cx - badge_r - 6, cy - badge_r - 6, cx + badge_r + 6, cy + badge_r + 6), fill=th["qr_bg"])
    draw_qr.ellipse((cx - badge_r, cy - badge_r, cx + badge_r, cy + badge_r), fill=th["banner_accent"])
    star_font = get_font(int(badge_r * 1.1), bold=True)
    draw_qr.text((cx, cy), "✦", fill=th["qr_bg"], font=star_font, anchor="mm")

    sticker_path = os.path.join(TEMP_DIR, f"{slug}_qr_sticker.png")
    qr_img.save(sticker_path, "PNG")

    W, H = 1080, 1350
    front = Image.new("RGB", (W, H), th["banner_bg"])
    df = ImageDraw.Draw(front)
    df.rectangle((36, 36, W - 36, H - 36), outline=th["banner_accent"], width=6)
    df.rectangle((54, 54, W - 54, H - 54), outline=th["banner_accent"], width=2)

    f_title = get_font(54, bold=True)
    f_sub = get_font(36, bold=False)
    f_foot = get_font(30, bold=True)
    f_small = get_font(26, bold=False)

    df.text((W // 2, 130), occasion.upper(), fill=th["banner_accent"], font=f_sub, anchor="mm")
    df.text((W // 2, 200), f"For: {recipient}", fill=th["banner_text"], font=f_title, anchor="mm")

    qr_resized = qr_img.resize((680, 680), Image.Resampling.LANCZOS)
    qr_box_x = (W - 720) // 2
    qr_box_y = 285
    df.rounded_rectangle((qr_box_x, qr_box_y, qr_box_x + 720, qr_box_y + 720), radius=32, fill=th["qr_bg"])
    front.paste(qr_resized, (qr_box_x + 20, qr_box_y + 20), qr_resized)

    df.text((W // 2, 1085), "Scan with Phone Camera to Open", fill=th["banner_text"], font=f_foot, anchor="mm")
    lock_label = "Protected with Private Passcode" if has_pin else "Instant Digital Keepsake"
    df.text((W // 2, 1145), lock_label, fill=th["banner_accent"], font=f_small, anchor="mm")
    df.text((W // 2, 1245), BRAND_NAME, fill=th["banner_text"], font=f_small, anchor="mm")

    front_path = os.path.join(TEMP_DIR, f"{slug}_front_card.png")
    front.save(front_path, "PNG")

    back = Image.new("RGB", (W, H), th["banner_bg"])
    db = ImageDraw.Draw(back)
    db.rectangle((36, 36, W - 36, H - 36), outline=th["banner_accent"], width=6)

    db.text((W // 2, 170), "HOW TO UNLOCK YOUR GIFT", fill=th["banner_accent"], font=f_title, anchor="mm")
    steps = [
        "1. Open your phone camera & scan the QR code",
        "2. Enter your secret passcode on the lock screen" if has_pin else "2. Tap the link to open your keepsake",
        "3. Tap the envelope, play music & enjoy!",
    ]
    y_pos = 310
    for st in steps:
        db.text((W // 2, y_pos), st, fill=th["banner_text"], font=f_sub, anchor="mm")
        y_pos += 75

    db.rounded_rectangle((180, 580, W - 180, 770), radius=24, fill=th["qr_bg"], outline=th["banner_accent"], width=4)
    db.text((W // 2, 625), "SECRET PASSCODE", fill=th["qr_fg"], font=f_small, anchor="mm")
    db.line((260, 715, W - 260, 715), fill=th["qr_fg"], width=4)

    db.text((W // 2, 920), f"To: {recipient}", fill=th["banner_text"], font=f_title, anchor="mm")
    db.text((W // 2, 995), f"Occasion: {occasion}", fill=th["banner_accent"], font=f_sub, anchor="mm")
    db.text((W // 2, 1230), f"Crafted by {BRAND_NAME}", fill=th["banner_text"], font=f_small, anchor="mm")

    back_path = os.path.join(TEMP_DIR, f"{slug}_back_card.png")
    back.save(back_path, "PNG")

    return [front_path, back_path, sticker_path]


# ==========================================
# DELUXE ANIMATED HTML KEEPSAKE BUILDER
# (4 Welcome Sounds + 3 Romantic Tracks + Envelope Letter + Secret Note + Ken Burns Slideshow)
# ==========================================
def build_gift_html(slug, recipient, occasion, theme_key, expiry_iso, payload_json_str, is_urdu):
    th = THEMES[theme_key]
    dir_attr = 'dir="rtl"' if is_urdu else 'dir="ltr"'
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{recipient} — {occasion}</title>
<style>
  :root {{
    --bg: {th['bg']};
    --card: {th['card']};
    --accent: {th['accent']};
    --accent2: {th['accent2']};
    --text: {th['text']};
    --muted: {th['muted']};
  }}
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{
    font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif;
    background: radial-gradient(circle at top, var(--card), var(--bg) 75%);
    color: var(--text);
    min-height: 100vh;
    display: flex;
    flex-direction: column;
    align-items: center;
    padding: 18px;
    overflow-x: hidden;
  }}
  .particles {{
    position: fixed;
    inset: 0;
    pointer-events: none;
    overflow: hidden;
    z-index: 0;
  }}
  .particle {{
    position: absolute;
    bottom: -20px;
    color: var(--accent);
    opacity: 0.35;
    animation: floatUp linear infinite;
  }}
  @keyframes floatUp {{
    0% {{ transform: translateY(0) scale(0.8); opacity: 0; }}
    20% {{ opacity: 0.45; }}
    100% {{ transform: translateY(-105vh) scale(1.25); opacity: 0; }}
  }}
  .container {{
    position: relative;
    z-index: 1;
    width: 100%;
    max-width: 680px;
    background: rgba(15, 12, 20, 0.78);
    backdrop-filter: blur(12px);
    border: 1.5px solid var(--accent);
    border-radius: 26px;
    padding: 26px 20px;
    box-shadow: 0 24px 60px rgba(0,0,0,0.75);
    text-align: center;
    animation: fadeInScale 0.8s ease;
  }}
  @keyframes fadeInScale {{
    from {{ opacity: 0; transform: translateY(18px) scale(0.97); }}
    to {{ opacity: 1; transform: translateY(0) scale(1); }}
  }}
  .badge {{
    display: inline-block;
    padding: 6px 18px;
    border-radius: 999px;
    border: 1px solid var(--accent);
    color: var(--accent2);
    font-size: 12px;
    letter-spacing: 2px;
    text-transform: uppercase;
    margin-bottom: 10px;
  }}
  h1 {{ font-size: 29px; color: var(--accent); margin-bottom: 6px; }}
  .sub {{ color: var(--muted); font-size: 14px; margin-bottom: 20px; }}
  input[type="password"] {{
    width: 80%;
    max-width: 270px;
    padding: 14px;
    font-size: 22px;
    text-align: center;
    letter-spacing: 7px;
    border-radius: 14px;
    border: 2px solid var(--accent);
    background: var(--bg);
    color: var(--text);
    margin-bottom: 16px;
  }}
  .btn {{
    background: linear-gradient(135deg, var(--accent), var(--accent2));
    color: #09090b;
    font-weight: 800;
    border: none;
    padding: 12px 26px;
    border-radius: 14px;
    font-size: 15px;
    cursor: pointer;
    transition: transform 0.2s, box-shadow 0.2s;
    box-shadow: 0 6px 20px rgba(0,0,0,0.4);
  }}
  .btn:hover {{ transform: translateY(-2px); }}

  /* Music & Welcome Sound Bar */
  .music-bar {{
    background: rgba(255,255,255,0.05);
    border: 1px solid rgba(255,255,255,0.12);
    border-radius: 16px;
    padding: 12px;
    margin: 14px 0 18px;
  }}
  .track-pills {{
    display: flex;
    flex-wrap: wrap;
    justify-content: center;
    gap: 8px;
    margin-top: 8px;
  }}
  .pill {{
    background: rgba(0,0,0,0.45);
    color: var(--accent2);
    border: 1px solid var(--accent);
    padding: 6px 12px;
    border-radius: 999px;
    font-size: 12px;
    cursor: pointer;
  }}
  .pill.active {{
    background: var(--accent);
    color: #000;
    font-weight: 700;
  }}

  /* Animated Envelope Letter */
  .envelope-wrap {{
    margin: 18px 0;
    cursor: pointer;
  }}
  .envelope-box {{
    background: linear-gradient(145deg, var(--card), rgba(0,0,0,0.5));
    border: 1.5px dashed var(--accent);
    border-radius: 18px;
    padding: 20px;
    transition: all 0.4s ease;
  }}
  .envelope-icon {{
    font-size: 40px;
    display: block;
    margin-bottom: 6px;
    animation: pulseGlow 2s infinite;
  }}
  @keyframes pulseGlow {{
    0%, 100% {{ transform: scale(1); }}
    50% {{ transform: scale(1.12); }}
  }}
  .letter-paper {{
    background: rgba(0,0,0,0.38);
    border-left: 4px solid var(--accent);
    border-right: 4px solid var(--accent);
    padding: 20px 18px;
    border-radius: 16px;
    font-size: 18px;
    line-height: 1.9;
    margin-top: 12px;
    white-space: pre-wrap;
    animation: unfoldLetter 0.6s ease;
  }}
  @keyframes unfoldLetter {{
    from {{ opacity: 0; transform: scaleY(0.7); }}
    to {{ opacity: 1; transform: scaleY(1); }}
  }}

  /* Animated Ken Burns Slideshow Stage */
  .slideshow-stage {{
    position: relative;
    width: 100%;
    height: 380px;
    border-radius: 20px;
    overflow: hidden;
    border: 2px solid var(--accent);
    margin: 18px 0;
    background: #000;
  }}
  .slide-img {{
    position: absolute;
    inset: 0;
    width: 100%;
    height: 100%;
    object-fit: cover;
    opacity: 0;
    transform: scale(1);
    transition: opacity 1.2s ease-in-out;
  }}
  .slide-img.active {{
    opacity: 1;
    animation: kenBurns 7s ease-in-out forwards;
  }}
  @keyframes kenBurns {{
    0% {{ transform: scale(1) translate(0, 0); }}
    100% {{ transform: scale(1.14) translate(-1.5%, -1.5%); }}
  }}
  .slide-caption {{
    position: absolute;
    bottom: 0;
    left: 0;
    right: 0;
    background: linear-gradient(transparent, rgba(0,0,0,0.88));
    color: var(--accent2);
    padding: 24px 14px 12px;
    font-size: 15px;
    font-weight: 600;
  }}

  /* Secret Message Reveal Box */
  .secret-box {{
    margin: 20px 0 10px;
    padding: 16px;
    border-radius: 18px;
    background: rgba(255,255,255,0.04);
    border: 1px solid var(--accent);
  }}
  .secret-reveal {{
    margin-top: 12px;
    padding: 14px;
    border-radius: 12px;
    background: rgba(0,0,0,0.45);
    color: var(--accent2);
    font-size: 16px;
    line-height: 1.7;
    animation: fadeInScale 0.5s ease;
  }}

  /* Full Memory Grid */
  .gallery {{
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(240px, 1fr));
    gap: 14px;
    margin-top: 18px;
  }}
  .photo-card {{
    background: rgba(0,0,0,0.35);
    border-radius: 16px;
    overflow: hidden;
    border: 1px solid rgba(255,255,255,0.12);
    transition: transform 0.3s ease;
  }}
  .photo-card:hover {{ transform: scale(1.02); }}
  .photo-card img {{ width: 100%; height: 240px; object-fit: cover; display: block; }}
  .caption {{ padding: 10px; color: var(--accent2); font-size: 14px; }}
  video {{ width: 100%; border-radius: 16px; margin-top: 16px; border: 1px solid var(--accent); }}
  .footer {{ margin-top: 26px; font-size: 12px; color: var(--muted); letter-spacing: 1px; }}
  .hidden {{ display: none !important; }}
  .err {{ color: #ff6b6b; margin-top: 10px; font-size: 14px; }}
</style>
</head>
<body>
<div class="particles" id="particles"></div>

<div class="container" id="lockBox">
  <div class="badge">{occasion}</div>
  <h1>For {recipient}</h1>
  <p class="sub">Enter your secret passcode to unlock your musical keepsake</p>
  <input type="password" id="pinInput" maxlength="8" inputmode="numeric" placeholder="••••">
  <br>
  <button class="btn" onclick="unlockGift()">✨ Unlock Surprise</button>
  <div class="err" id="errMsg"></div>
</div>

<div class="container hidden" id="giftBox">
  <div class="badge">{occasion}</div>
  <h1>For {recipient}</h1>

  <!-- Music & 4 Welcome Sound Controls -->
  <div class="music-bar">
    <div style="font-size:13px;color:var(--accent2);" id="nowPlaying">🎵 Romantic Melody Ready</div>
    <div class="track-pills" id="trackPills"></div>
    <audio id="customAudioPlayer" controls style="width:100%;margin-top:10px;height:36px;" class="hidden"></audio>
  </div>

  <!-- Interactive Animated Envelope Letter -->
  <div class="envelope-wrap" onclick="toggleEnvelope()">
    <div class="envelope-box" id="envelopeCover">
      <span class="envelope-icon">💌</span>
      <strong style="color:var(--accent2);">Tap to Open Your Special Letter</strong>
    </div>
    <div class="letter-paper hidden" id="letterText" {dir_attr}></div>
  </div>

  <!-- Animated Ken Burns Slideshow -->
  <div class="slideshow-stage hidden" id="slideshowStage"></div>

  <!-- Optional Video -->
  <div id="mediaVideo"></div>

  <!-- Secret Message Reveal -->
  <div class="secret-box hidden" id="secretSection">
    <button class="btn" onclick="revealSecret()">🔐 Tap to Reveal Secret Message</button>
    <div class="secret-reveal hidden" id="secretText" {dir_attr}></div>
  </div>

  <!-- Photo Grid -->
  <div class="gallery" id="photoGallery"></div>

  <div class="footer">Crafted with love by {BRAND_NAME}</div>
</div>

<script>
const EXPIRY = new Date("{expiry_iso}");
const PAYLOAD = {payload_json_str};

// Floating Hearts / Sparkles Background
(function spawnParticles() {{
  const box = document.getElementById("particles");
  const icons = ["✦", "♥", "✨", "❖"];
  for (let i = 0; i < 18; i++) {{
    const el = document.createElement("div");
    el.className = "particle";
    el.textContent = icons[i % icons.length];
    el.style.left = Math.random() * 100 + "%";
    el.style.fontSize = (12 + Math.random() * 14) + "px";
    el.style.animationDuration = (7 + Math.random() * 9) + "s";
    el.style.animationDelay = (Math.random() * 5) + "s";
    box.appendChild(el);
  }}
}})();

// ==========================================
// 4 WELCOME SOUNDS + 3 ROMANTIC MELODY ENGINE (Web Audio API)
// ==========================================
let audioCtx = null;
let melodyTimer = null;
let currentTrackIdx = 0;

function ensureAudio() {{
  if (!audioCtx) {{
    audioCtx = new (window.AudioContext || window.webkitAudioContext)();
  }}
  if (audioCtx.state === "suspended") audioCtx.resume();
}}

// 4 Welcome / Interactive Sound Effects
function playWelcomeSound(type) {{
  try {{
    ensureAudio();
    const now = audioCtx.currentTime;
    const patterns = {{
      1: [523.25, 659.25, 783.99, 1046.50], // Welcome Chime
      2: [440, 554.37, 659.25, 880],       // Envelope Open Sparkle
      3: [587.33, 739.99, 880, 1174.66],   // Secret Reveal Magic
      4: [659.25, 783.99]                  // Gentle Slide Swoosh
    }};
    const notes = patterns[type] || patterns[1];
    notes.forEach((freq, idx) => {{
      const osc = audioCtx.createOscillator();
      const gain = audioCtx.createGain();
      osc.type = "sine";
      osc.frequency.setValueAtTime(freq, now + idx * 0.11);
      gain.gain.setValueAtTime(0.001, now + idx * 0.11);
      gain.gain.exponentialRampToValueAtTime(0.14, now + idx * 0.11 + 0.03);
      gain.gain.exponentialRampToValueAtTime(0.0001, now + idx * 0.11 + 0.55);
      osc.connect(gain);
      gain.connect(audioCtx.destination);
      osc.start(now + idx * 0.11);
      osc.stop(now + idx * 0.11 + 0.6);
    }});
  }} catch (e) {{}}
}}

// 3 Built-in Indian Romantic / Wedding Melodies
const BUILTIN_MELODIES = [
  {{
    name: "🎶 Chahoge Tum Jaisa (Romantic)",
    tempo: 420,
    notes: [329.63, 392.00, 440.00, 493.88, 523.25, 493.88, 440.00, 392.00, 349.23, 392.00, 440.00, 392.00, 329.63]
  }},
  {{
    name: "🎶 Royal Wedding Sitar",
    tempo: 360,
    notes: [293.66, 369.99, 440.00, 493.88, 587.33, 554.37, 493.88, 440.00, 369.99, 440.00, 329.63, 293.66]
  }},
  {{
    name: "🎶 Dil Ki Dhadkan (Soft Piano)",
    tempo: 480,
    notes: [261.63, 329.63, 392.00, 493.88, 523.25, 493.88, 392.00, 329.63, 293.66, 349.23, 440.00, 392.00]
  }}
];

function stopAllMusic() {{
  if (melodyTimer) {{
    clearInterval(melodyTimer);
    melodyTimer = null;
  }}
  const player = document.getElementById("customAudioPlayer");
  player.pause();
}}

function startBuiltinMelody(idx) {{
  stopAllMusic();
  ensureAudio();
  const track = BUILTIN_MELODIES[idx] || BUILTIN_MELODIES[0];
  document.getElementById("nowPlaying").textContent = "Playing: " + track.name;
  let step = 0;
  melodyTimer = setInterval(() => {{
    try {{
      const freq = track.notes[step % track.notes.length];
      const now = audioCtx.currentTime;
      const osc = audioCtx.createOscillator();
      const gain = audioCtx.createGain();
      osc.type = "triangle";
      osc.frequency.setValueAtTime(freq, now);
      gain.gain.setValueAtTime(0.001, now);
      gain.gain.exponentialRampToValueAtTime(0.09, now + 0.04);
      gain.gain.exponentialRampToValueAtTime(0.0001, now + (track.tempo / 1000) * 1.3);
      osc.connect(gain);
      gain.connect(audioCtx.destination);
      osc.start(now);
      osc.stop(now + (track.tempo / 1000) * 1.35);
      step++;
    }} catch (e) {{}}
  }}, track.tempo);
}}

function setupMusicControls(customAudios, defaultSong) {{
  const pillsBox = document.getElementById("trackPills");
  const player = document.getElementById("customAudioPlayer");
  pillsBox.innerHTML = "";

  const allTracks = [];
  (customAudios || []).forEach((a) => allTracks.push({{ type: "file", title: "🎵 " + a.title, src: a.src }}));
  BUILTIN_MELODIES.forEach((m, i) => allTracks.push({{ type: "synth", title: m.name, idx: i }}));

  allTracks.forEach((tr, index) => {{
    const btn = document.createElement("button");
    btn.className = "pill";
    btn.textContent = tr.title;
    btn.onclick = () => {{
      document.querySelectorAll(".pill").forEach(p => p.classList.remove("active"));
      btn.classList.add("active");
      if (tr.type === "file") {{
        stopAllMusic();
        player.classList.remove("hidden");
        player.src = tr.src;
        player.play().catch(() => {{}});
        document.getElementById("nowPlaying").textContent = "Playing: " + tr.title;
      }} else {{
        player.classList.add("hidden");
        startBuiltinMelody(tr.idx);
      }}
    }};
    pillsBox.appendChild(btn);
  }});

  // Auto-select first track
  if (pillsBox.firstChild) {{
    pillsBox.firstChild.click();
  }}
}}

function toggleEnvelope() {{
  const letter = document.getElementById("letterText");
  if (letter.classList.contains("hidden")) {{
    playWelcomeSound(2);
    letter.classList.remove("hidden");
  }} else {{
    letter.classList.add("hidden");
  }}
}}

function revealSecret() {{
  playWelcomeSound(3);
  document.getElementById("secretText").classList.remove("hidden");
}}

function b64ToBytes(b64) {{
  const bin = atob(b64);
  const arr = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) arr[i] = bin.charCodeAt(i);
  return arr;
}}

function renderContent(data) {{
  playWelcomeSound(1);
  document.getElementById("lockBox").classList.add("hidden");
  document.getElementById("giftBox").classList.remove("hidden");
  document.getElementById("letterText").textContent = data.letter || "";

  // Setup 3 Romantic Melodies + Custom MP3s
  setupMusicControls(data.audios || [], data.song || "1");

  // Secret Message
  if (data.secret) {{
    document.getElementById("secretSection").classList.remove("hidden");
    document.getElementById("secretText").textContent = data.secret;
  }}

  // Video
  if (data.video) {{
    document.getElementById("mediaVideo").innerHTML =
      `<video controls playsinline src="${{data.video}}"></video>`;
  }}

  // Animated Ken Burns Slideshow + Grid
  const photos = data.photos || [];
  const captions = data.captions || [];
  const stage = document.getElementById("slideshowStage");
  const gal = document.getElementById("photoGallery");
  gal.innerHTML = "";

  if (photos.length > 0) {{
    stage.classList.remove("hidden");
    stage.innerHTML = photos.map((src, i) => `
      <img src="${{src}}" class="slide-img ${{i === 0 ? 'active' : ''}}" id="slide_${{i}}">
    `).join("") + `<div class="slide-caption" id="slideCap">${{captions[0] || "Precious Memory #1"}}</div>`;

    if (photos.length > 1) {{
      let cur = 0;
      setInterval(() => {{
        document.getElementById("slide_" + cur).classList.remove("active");
        cur = (cur + 1) % photos.length;
        document.getElementById("slide_" + cur).classList.add("active");
        document.getElementById("slideCap").textContent = captions[cur] || `Precious Memory #${{cur + 1}}`;
        playWelcomeSound(4);
      }}, 4500);
    }}
  }}

  photos.forEach((src, i) => {{
    const cap = captions[i] || "";
    const div = document.createElement("div");
    div.className = "photo-card";
    div.innerHTML = `<img src="${{src}}" loading="lazy">` + (cap ? `<div class="caption">${{cap}}</div>` : "");
    gal.appendChild(div);
  }});
}}

async function unlockGift() {{
  const pin = document.getElementById("pinInput").value.trim();
  const err = document.getElementById("errMsg");
  err.textContent = "";
  try {{
    const salt = b64ToBytes(PAYLOAD.salt);
    const iv = b64ToBytes(PAYLOAD.iv);
    const cipher = b64ToBytes(PAYLOAD.data);
    const enc = new TextEncoder();
    const keyMat = await crypto.subtle.importKey("raw", enc.encode(pin), "PBKDF2", false, ["deriveKey"]);
    const key = await crypto.subtle.deriveKey(
      {{ name: "PBKDF2", salt: salt, iterations: 100000, hash: "SHA-256" }},
      keyMat,
      {{ name: "AES-GCM", length: 256 }},
      false,
      ["decrypt"]
    );
    const plain = await crypto.subtle.decrypt({{ name: "AES-GCM", iv: iv }}, key, cipher);
    const obj = JSON.parse(new TextDecoder().decode(plain));
    renderContent(obj);
  }} catch (e) {{
    err.textContent = "Incorrect passcode. Please try again.";
  }}
}}

window.addEventListener("DOMContentLoaded", () => {{
  if (new Date() > EXPIRY) {{
    document.getElementById("lockBox").innerHTML = "<h1>Link Expired</h1><p class='sub'>This keepsake link is no longer active.</p>";
    return;
  }}
  if (!PAYLOAD.encrypted) {{
    renderContent(PAYLOAD);
  }}
}});
</script>
</body>
</html>"""


# ==========================================
# ADMIN COMMANDS (!help, !list, !extend, !delete)
# ==========================================
def handle_admin_command(text, state):
    cmd = text.strip()
    low = cmd.lower()

    if low == "!help":
        help_msg = (
            "**Auto Empires QR Gift Bot — Deluxe Guide**\n"
            "Send photos (up to 15 JPG/PNG/HEIC) + up to 3 MP3 songs + optional MP4 with:\n"
            "```text\n"
            "Name: Client Name\n"
            "Occasion: Happy Birthday\n"
            "Theme: Rose\n"
            "PIN: 1234\n"
            "Days: 45\n"
            "AI Letter: Urdu\n"
            "Secret: Your hidden secret message here\n"
            "Captions: Memory 1 | Memory 2\n"
            "```\n"
            "**Admin Commands:** `!list`, `!extend <slug> 30`, `!delete <slug>`"
        )
        send_discord_message(help_msg)
        return True

    if low == "!list":
        gifts = state.get("gifts", {})
        if not gifts:
            send_discord_message("Abhi koi active QR gift maujood nahi hai.")
            return True
        now = datetime.now(timezone.utc)
        lines = ["**Active QR Gift Links:**"]
        for sl, info in gifts.items():
            exp = datetime.fromisoformat(info["expires_at"])
            rem = max(0, (exp - now).days)
            lines.append(f"• `{sl}` — **{info['name']}** ({rem} days left) → {BASE_URL}/gifts/{sl}/")
        send_discord_message("\n".join(lines))
        return True

    if low.startswith("!extend "):
        parts = cmd.split()
        if len(parts) >= 3 and parts[1] in state.get("gifts", {}):
            slug = parts[1]
            add_days = int(re.sub(r"\D", "", parts[2]) or "30")
            cur_exp = datetime.fromisoformat(state["gifts"][slug]["expires_at"])
            new_exp = cur_exp + timedelta(days=add_days)
            state["gifts"][slug]["expires_at"] = new_exp.isoformat()
            send_discord_message(f"✅ `{slug}` mein **{add_days} din** barha diye gaye hain (New expiry: {new_exp.date()}).")
        else:
            send_discord_message("❌ Slug nahi mila. `!list` se sahi slug check karein.")
        return True

    if low.startswith("!delete "):
        parts = cmd.split()
        if len(parts) >= 2 and parts[1] in state.get("gifts", {}):
            slug = parts[1]
            del state["gifts"][slug]
            target_dir = os.path.join(GIFTS_DIR, slug)
            if os.path.exists(target_dir):
                shutil.rmtree(target_dir, ignore_errors=True)
            send_discord_message(f"🗑️ Gift `{slug}` delete kar diya gaya hai.")
        else:
            send_discord_message("❌ Slug nahi mila. `!list` se sahi slug check karein.")
        return True

    return False


# ==========================================
# MAIN EXECUTION LOOP
# ==========================================
def main():
    if not DISCORD_TOKEN or not CHANNEL_ID:
        raise RuntimeError("Missing DISCORD_BOT_TOKEN or QR_ORDERS_CHANNEL_ID")

    state = load_state()
    processed = set(state.get("processed_ids", []))
    messages = fetch_messages(limit=20)
    os.makedirs(GIFTS_DIR, exist_ok=True)

    for msg in messages:
        mid = str(msg.get("id", ""))
        if not mid or mid in processed:
            continue
        if msg.get("author", {}).get("bot"):
            processed.add(mid)
            continue

        content = (msg.get("content") or "").strip()
        attachments = msg.get("attachments") or []

        if content.startswith("!"):
            if handle_admin_command(content, state):
                add_reaction(mid)
                processed.add(mid)
            continue

        if "name:" not in content.lower():
            continue

        order = parse_order(content)
        if not order["name"]:
            continue

        photos, audios, video_b64 = download_and_prepare_media(attachments)
        if not photos and not video_b64:
            send_discord_message(
                f"⚠️ **{order['name']}** ke order ke saath koi photo ya video attach nahi thi! "
                f"Kam az kam 1 photo attach kar ke dubara bhejein."
            )
            processed.add(mid)
            continue

        slug = make_slug(order["name"])
        if order["message"]:
            letter = order["message"]
            is_urdu = any("\u0600" <= ch <= "\u06FF" for ch in letter)
        else:
            lang = order["ai_letter"] or "English"
            is_urdu = lang.lower().startswith("ur")
            letter = generate_ai_letter(order["name"], order["occasion"], lang)

        payload_data = {
            "encrypted": False,
            "name": order["name"],
            "occasion": order["occasion"],
            "letter": letter,
            "secret": order["secret"],
            "song": order["song"],
            "photos": photos,
            "captions": order["captions"],
            "audios": audios,
            "video": video_b64,
        }

        if order["pin"]:
            final_payload = encrypt_payload(payload_data, order["pin"])
        else:
            final_payload = payload_data

        expiry_dt = datetime.now(timezone.utc) + timedelta(days=order["days"])
        expiry_iso = expiry_dt.isoformat()

        gift_folder = os.path.join(GIFTS_DIR, slug)
        os.makedirs(gift_folder, exist_ok=True)
        html_content = build_gift_html(
            slug=slug,
            recipient=order["name"],
            occasion=order["occasion"],
            theme_key=order["theme"],
            expiry_iso=expiry_iso,
            payload_json_str=json.dumps(final_payload, ensure_ascii=False),
            is_urdu=is_urdu,
        )
        with open(os.path.join(gift_folder, "index.html"), "w", encoding="utf-8") as hf:
            hf.write(html_content)

        gift_url = f"{BASE_URL}/gifts/{slug}/"
        card_files = generate_qr_pack(
            gift_url=gift_url,
            recipient=order["name"],
            occasion=order["occasion"],
            theme_key=order["theme"],
            has_pin=bool(order["pin"]),
            slug=slug,
        )

        pin_info = f"🔐 **PIN:** `{order['pin']}`" if order["pin"] else "🔓 **PIN:** None (Open Link)"
        reply_text = (
            f"✅ **Deluxe QR Gift Pack Ready for {order['name']}!**\n"
            f"🔗 **Live Link:** {gift_url}\n"
            f"{pin_info} | 🎨 **Theme:** `{order['theme'].title()}` | ⏳ **Valid:** `{order['days']} days`\n"
            f"🆔 **Slug:** `{slug}`"
        )
        send_discord_message(reply_text, files=card_files)
        add_reaction(mid)

        state["gifts"][slug] = {
            "name": order["name"],
            "occasion": order["occasion"],
            "created_at": datetime.now(timezone.utc).isoformat(),
            "expires_at": expiry_iso,
        }
        processed.add(mid)

    state["processed_ids"] = list(processed)[-200:]
    save_state(state)

    if os.path.exists(TEMP_DIR):
        shutil.rmtree(TEMP_DIR, ignore_errors=True)


if __name__ == "__main__":
    main()
