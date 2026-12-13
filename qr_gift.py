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

BASE_URL = os.environ.get("GIFT_BASE_URL", "https://tiktokAgent.github.io/auto_empires").rstrip("/")
BRAND_NAME = "BABA JI DESIGNER"
STATE_FILE = "processed_qr_orders.json"
GIFTS_DIR = "gifts"
TEMP_DIR = "tmp_qr_assets"

# 4 Built-in Song Presets (Upload song1.mp3 .. song4.mp3 in /songs/ folder on GitHub)
REPO_SONGS = [
    {"id": "1", "title": "Chahoge Tum Jaisa", "url": f"{BASE_URL}/songs/song1.mp3"},
    {"id": "2", "title": "Bin Tere Ye Jahan", "url": f"{BASE_URL}/songs/song2.mp3"},
    {"id": "3", "title": "Happy Birthday Song", "url": f"{BASE_URL}/songs/song3.mp3"},
    {"id": "4", "title": "Romantic Heartbeat", "url": f"{BASE_URL}/songs/song4.mp3"},
]

HEADERS = {
    "Authorization": f"Bot {DISCORD_TOKEN}",
    "User-Agent": "AutoEmpiresQRBot/5.2"
}

THEMES = {
    "rose": {
        "name": "Rose Romance",
        "bg": "#1f0815",
        "bg2": "#380e26",
        "card": "#2d0b1e",
        "accent": "#ff4d8d",
        "accent2": "#ffb3c6",
        "text": "#fff0f5",
        "muted": "#f4b8ce",
        "qr_fg": (136, 14, 79),
        "qr_bg": (255, 245, 248),
        "banner_bg": (41, 12, 29),
        "banner_accent": (255, 77, 141),
        "banner_text": (255, 240, 245),
    },
    "gold": {
        "name": "Royal Gold",
        "bg": "#120e07",
        "bg2": "#261d0d",
        "card": "#1c160b",
        "accent": "#d4af37",
        "accent2": "#f8e7b4",
        "text": "#fdf8e8",
        "muted": "#decb98",
        "qr_fg": (115, 82, 10),
        "qr_bg": (255, 252, 240),
        "banner_bg": (22, 18, 10),
        "banner_accent": (212, 175, 55),
        "banner_text": (253, 248, 232),
    },
    "party": {
        "name": "Midnight Party",
        "bg": "#071226",
        "bg2": "#102752",
        "card": "#0d1d3d",
        "accent": "#38bdf8",
        "accent2": "#a5f3fc",
        "text": "#f0f9ff",
        "muted": "#bae6fd",
        "qr_fg": (12, 74, 110),
        "qr_bg": (240, 249, 255),
        "banner_bg": (13, 28, 58),
        "banner_accent": (56, 189, 248),
        "banner_text": (240, 249, 255),
    },
}


# ==========================================
# STATE & ROOT LANDING PAGE MANAGEMENT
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


def ensure_root_index():
    root_html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{BRAND_NAME} — Interactive QR Digital Gifts</title>
</head>
<body style="background:#120e07;color:#f8e7b4;font-family:sans-serif;text-align:center;padding:18vh 20px;">
  <h1 style="color:#d4af37;letter-spacing:2px;">{BRAND_NAME}</h1>
  <p style="max-width:460px;margin:14px auto;line-height:1.6;">
    Scan your personalized QR Gift Card with your phone camera to unlock your musical 3D keepsake.
  </p>
</body>
</html>"""
    with open("index.html", "w", encoding="utf-8") as f:
        f.write(root_html)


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
# AI LETTER GENERATOR
# ==========================================
def generate_ai_letter(name, occasion, lang="English"):
    is_urdu = lang.lower().startswith("ur")
    if is_urdu:
        prompt = (
            f"Write a deeply emotional, heartfelt 5-line keepsake gift letter in natural Urdu script "
            f"for '{name}' on '{occasion}'. Output ONLY the Urdu text without quotes."
        )
    else:
        prompt = (
            f"Write a deeply emotional, warm 5-line keepsake gift letter in English "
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
        return (
            f"پیارے {name}،\n"
            f"{occasion} کے اس خوبصورت موقع پر دل کی گہرائیوں سے دعا ہے کہ آپ کی زندگی ہمیشہ محبت، "
            f"خوشیوں اور مسکراہٹوں سے مہکتی رہے۔ آپ میری زندگی کا سب سے قیمتی حصہ ہیں۔"
        )
    return (
        f"Dear {name},\n"
        f"On your special {occasion}, I want you to know how truly precious you are to me. "
        f"You bring warmth, joy, and light into every single day. Wishing you endless happiness always!"
    )


# ==========================================
# OCCASION MODE DETECTOR
# ==========================================
def detect_occasion_mode(occasion_text):
    low = occasion_text.lower()
    if any(w in low for w in ("birth", "bday", "janam", "salgirah")):
        return "birthday"
    if any(w in low for w in ("wed", "nikah", "shadi", "shaadi", "anniv", "engage", "mangni", "mehndi", "barat", "walima")):
        return "wedding"
    if any(w in low for w in ("eid", "ramadan", "mubarak")):
        return "eid"
    return "love"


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
        "theme": "rose",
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
            if "gold" in t or "royal" in t:
                data["theme"] = "gold"
            elif "party" in t or "blue" in t:
                data["theme"] = "party"
            else:
                data["theme"] = "rose"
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


def generate_qr_pack(gift_url, recipient, occasion, theme_key, has_pin, slug, gift_folder):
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
    draw_qr.text((cx, cy), "♥", fill=th["qr_bg"], font=star_font, anchor="mm")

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
    lock_label = "Protected with Private Passcode" if has_pin else "Instant Interactive Keepsake"
    df.text((W // 2, 1145), lock_label, fill=th["banner_accent"], font=f_small, anchor="mm")
    df.text((W // 2, 1245), BRAND_NAME, fill=th["banner_text"], font=f_small, anchor="mm")

    front_path = os.path.join(TEMP_DIR, f"{slug}_front_card.png")
    front.save(front_path, "PNG")
    # Also save front_card.png inside gift_folder for direct 1-click download
    front.save(os.path.join(gift_folder, "qr_card.png"), "PNG")

    back = Image.new("RGB", (W, H), th["banner_bg"])
    db = ImageDraw.Draw(back)
    db.rectangle((36, 36, W - 36, H - 36), outline=th["banner_accent"], width=6)

    db.text((W // 2, 170), "HOW TO UNLOCK YOUR GIFT", fill=th["banner_accent"], font=f_title, anchor="mm")
    steps = [
        "1. Open your phone camera & scan the QR code",
        "2. Enter your secret passcode on the lock screen" if has_pin else "2. Tap the link to open your surprise",
        "3. Select your song, pop balloons & enjoy!",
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
# SMART OCCASION-ADAPTIVE INTERACTIVE HTML BUILDER
# ==========================================
def build_gift_html(slug, recipient, occasion, theme_key, expiry_iso, payload_json_str, is_urdu, mode):
    th = THEMES[theme_key]
    dir_attr = 'dir="rtl"' if is_urdu else 'dir="ltr"'
    repo_songs_json = json.dumps(REPO_SONGS, ensure_ascii=False)

    if mode == "birthday":
        hero_emoji = "🐥"
        hero_prop = "🎂"
        step3_tag = "Make A Wish"
        step3_title = f"Blow the candle, {recipient} 🕯️"
        step3_icon_off = "🔥"
        step3_base = "🎂"
        step3_sub = "Blow into your phone mic or tap below"
        step3_btn = "💨 Blow Out Candle"
        step3_done = "✨ Close your eyes & make a wish! ✨"
        final_trio = "🧸🎂🐰"
    elif mode == "wedding":
        hero_emoji = "💍"
        hero_prop = "💞"
        step3_tag = "Forever Together"
        step3_title = f"Light the Love Rings, {recipient} ✨"
        step3_icon_off = "✨"
        step3_base = "💍"
        step3_sub = "Tap below to bless this beautiful bond"
        step3_btn = "💖 Illuminate Our Bond"
        step3_done = "✨ May your journey together always shine! ✨"
        final_trio = "💍💐🕊️"
    elif mode == "eid":
        hero_emoji = "🌙"
        hero_prop = "✨"
        step3_tag = "Eid Mubarak"
        step3_title = f"Light the Eid Lantern, {recipient} 🏮"
        step3_icon_off = "✨"
        step3_base = "🏮"
        step3_sub = "Tap below to illuminate the Eid lantern"
        step3_btn = "✨ Light Eid Lantern"
        step3_done = "🌙 Eid Mubarak! May peace & joy fill your home! 🌙"
        final_trio = "🌙🕌✨"
    else:
        hero_emoji = "🧸"
        hero_prop = "💖"
        step3_tag = "From The Heart"
        step3_title = f"Light Up My Heart, {recipient} 💓"
        step3_icon_off = "✨"
        step3_base = "💝"
        step3_sub = "Tap below to send a spark of love"
        step3_btn = "💖 Tap to Light Up"
        step3_done = "✨ You make every single moment magical! ✨"
        final_trio = "🧸💖🌹"

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no">
<title>{recipient} — {occasion}</title>
<style>
  :root {{
    --bg: {th['bg']};
    --bg2: {th['bg2']};
    --card: {th['card']};
    --accent: {th['accent']};
    --accent2: {th['accent2']};
    --text: {th['text']};
    --muted: {th['muted']};
  }}
  * {{ box-sizing: border-box; margin: 0; padding: 0; -webkit-tap-highlight-color: transparent; }}
  body {{
    font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif;
    background: radial-gradient(circle at top, var(--bg2), var(--bg) 80%);
    color: var(--text);
    min-height: 100vh;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: flex-start;
    padding: 14px;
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
    bottom: -24px;
    color: var(--accent);
    opacity: 0.4;
    animation: floatUp linear infinite;
  }}
  @keyframes floatUp {{
    0% {{ transform: translateY(0) scale(0.8); opacity: 0; }}
    20% {{ opacity: 0.5; }}
    100% {{ transform: translateY(-108vh) scale(1.3); opacity: 0; }}
  }}

  /* Top 4-Song Selector Bar */
  .music-dock {{
    position: relative;
    z-index: 20;
    width: 100%;
    max-width: 460px;
    background: rgba(18, 10, 22, 0.92);
    border: 1px solid var(--accent);
    border-radius: 20px;
    padding: 10px 12px;
    margin-bottom: 12px;
    box-shadow: 0 10px 25px rgba(0,0,0,0.55);
    text-align: center;
  }}
  .music-header {{
    display: flex;
    align-items: center;
    justify-content: space-between;
    font-size: 12px;
    color: var(--accent2);
    margin-bottom: 8px;
    font-weight: 700;
  }}
  .song-grid {{
    display: grid;
    grid-template-columns: repeat(2, 1fr);
    gap: 6px;
  }}
  .song-btn {{
    background: rgba(255,255,255,0.06);
    color: var(--text);
    border: 1px solid rgba(255,255,255,0.2);
    padding: 7px 8px;
    border-radius: 12px;
    font-size: 11.5px;
    font-weight: 600;
    cursor: pointer;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }}
  .song-btn.active {{
    background: linear-gradient(135deg, var(--accent), var(--accent2));
    color: #09090b;
    font-weight: 800;
    border-color: transparent;
  }}

  .stage-card {{
    position: relative;
    z-index: 2;
    width: 100%;
    max-width: 460px;
    min-height: 510px;
    background: rgba(22, 12, 24, 0.88);
    backdrop-filter: blur(14px);
    border: 1.5px solid var(--accent);
    border-radius: 28px;
    padding: 24px 18px;
    box-shadow: 0 24px 60px rgba(0,0,0,0.75);
    text-align: center;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    animation: popIn 0.55s cubic-bezier(.18,.89,.32,1.28);
  }}
  @keyframes popIn {{
    from {{ opacity: 0; transform: scale(0.92) translateY(16px); }}
    to {{ opacity: 1; transform: scale(1) translateY(0); }}
  }}
  .step-tag {{
    font-size: 11px;
    letter-spacing: 2px;
    text-transform: uppercase;
    color: var(--accent2);
    border: 1px solid var(--accent);
    padding: 4px 14px;
    border-radius: 999px;
    margin-bottom: 12px;
  }}
  h1 {{ font-size: 25px; color: var(--accent); margin-bottom: 6px; }}
  h2 {{ font-size: 21px; color: var(--accent2); margin-bottom: 8px; }}
  .sub {{ color: var(--muted); font-size: 13.5px; margin-bottom: 16px; line-height: 1.5; }}

  .btn {{
    background: linear-gradient(135deg, var(--accent), var(--accent2));
    color: #09090b;
    font-weight: 800;
    border: none;
    padding: 13px 28px;
    border-radius: 999px;
    font-size: 15px;
    cursor: pointer;
    margin-top: 14px;
    box-shadow: 0 8px 24px rgba(0,0,0,0.45);
    text-decoration: none;
    display: inline-block;
  }}
  .btn:active {{ transform: scale(0.95); }}

  /* STEP 0: Heart Keypad Lock */
  .heart-lock {{
    font-size: 56px;
    margin-bottom: 6px;
    animation: heartbeat 1.6s infinite;
  }}
  @keyframes heartbeat {{
    0%, 100% {{ transform: scale(1); }}
    30% {{ transform: scale(1.15); }}
    60% {{ transform: scale(1.05); }}
  }}
  .pin-dots {{
    display: flex;
    gap: 10px;
    justify-content: center;
    margin: 10px 0 16px;
  }}
  .pin-box {{
    width: 44px;
    height: 48px;
    border-radius: 12px;
    border: 2px solid var(--accent);
    background: rgba(0,0,0,0.4);
    font-size: 22px;
    font-weight: 800;
    color: var(--accent2);
    display: flex;
    align-items: center;
    justify-content: center;
  }}
  .keypad {{
    display: grid;
    grid-template-columns: repeat(3, 68px);
    gap: 10px;
    justify-content: center;
  }}
  .key-btn {{
    height: 52px;
    border-radius: 16px;
    border: 1px solid rgba(255,255,255,0.2);
    background: rgba(255,255,255,0.07);
    color: var(--text);
    font-size: 20px;
    font-weight: 700;
    cursor: pointer;
  }}
  .key-btn:active {{ background: var(--accent); color: #000; }}

  /* STEP 1: 3D Animated Intro */
  .coconut-scene {{
    position: relative;
    width: 230px;
    height: 215px;
    margin: 8px auto;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: flex-end;
  }}
  .duck-hero {{
    font-size: 84px;
    z-index: 2;
    animation: duckBounce 1.4s ease-in-out infinite;
    filter: drop-shadow(0 10px 15px rgba(0,0,0,0.5));
  }}
  .mini-cake {{
    font-size: 44px;
    margin-top: -22px;
    z-index: 3;
    animation: candleFlicker 0.6s infinite alternate;
  }}
  .coconut-shell {{
    width: 185px;
    height: 64px;
    background: linear-gradient(180deg, var(--accent), var(--card));
    border: 3px solid var(--accent2);
    border-radius: 0 0 95px 95px;
    margin-top: -14px;
    box-shadow: 0 12px 25px rgba(0,0,0,0.6);
  }}
  @keyframes duckBounce {{
    0%, 100% {{ transform: translateY(0) rotate(-3deg); }}
    50% {{ transform: translateY(-12px) rotate(3deg); }}
  }}

  /* STEP 2: Pop 4 Balloons */
  .balloon-grid {{
    display: grid;
    grid-template-columns: repeat(2, 120px);
    gap: 16px;
    margin: 14px 0;
  }}
  .balloon-slot {{
    height: 115px;
    display: flex;
    align-items: center;
    justify-content: center;
    cursor: pointer;
  }}
  .balloon {{
    width: 76px;
    height: 92px;
    border-radius: 50% 50% 48% 48%;
    display: flex;
    align-items: center;
    justify-content: center;
    font-size: 28px;
    box-shadow: inset -8px -10px 18px rgba(0,0,0,0.35), 0 10px 20px rgba(0,0,0,0.4);
    animation: sway 2.2s ease-in-out infinite;
    position: relative;
  }}
  .balloon::after {{
    content: "▼";
    position: absolute;
    bottom: -13px;
    font-size: 12px;
    color: inherit;
  }}
  @keyframes sway {{
    0%, 100% {{ transform: translateY(0) rotate(-4deg); }}
    50% {{ transform: translateY(-8px) rotate(4deg); }}
  }}
  .revealed-word {{
    font-size: 23px;
    font-weight: 800;
    color: var(--accent2);
    animation: popIn 0.4s ease;
  }}

  /* STEP 3: Interactive Wish / Candle / Lantern */
  .cake-box {{ margin: 14px 0; }}
  .flame {{
    font-size: 42px;
    display: block;
    animation: candleFlicker 0.35s infinite alternate;
    transition: opacity 0.5s, transform 0.5s;
  }}
  .flame.blown {{ opacity: 0; transform: translateY(-20px) scale(0.2); }}
  .flame.glowing {{ transform: scale(1.45); filter: drop-shadow(0 0 20px gold); }}
  @keyframes candleFlicker {{
    from {{ transform: scale(1) rotate(-3deg); }}
    to {{ transform: scale(1.12) rotate(3deg); }}
  }}
  .big-cake {{ font-size: 90px; line-height: 1; }}

  /* STEP 4: Rose Bouquet */
  .bouquet-wrap {{
    position: relative;
    width: 100%;
    height: 265px;
    display: flex;
    align-items: center;
    justify-content: center;
    margin: 8px 0;
  }}
  .bouquet-center {{
    font-size: 108px;
    animation: heartbeat 2.4s infinite;
  }}
  .love-chip {{
    position: absolute;
    background: rgba(255,255,255,0.94);
    color: #1f0815;
    font-size: 11px;
    font-weight: 700;
    padding: 6px 11px;
    border-radius: 999px;
    box-shadow: 0 6px 16px rgba(0,0,0,0.35);
  }}

  /* STEP 5: Swipeable Photo Cards */
  .photo-stage {{
    width: 100%;
    max-width: 320px;
    background: #fff;
    color: #18181b;
    padding: 12px 12px 16px;
    border-radius: 20px;
    box-shadow: 0 18px 40px rgba(0,0,0,0.65);
    cursor: pointer;
    margin: 8px auto;
  }}
  .photo-stage img {{
    width: 100%;
    height: 280px;
    object-fit: cover;
    border-radius: 14px;
    display: block;
  }}
  .polaroid-cap {{
    margin-top: 10px;
    font-size: 15px;
    font-weight: 800;
    color: #9d174d;
  }}

  /* STEP 6: Golden Envelope + Typewriter Letter */
  .envelope-card {{
    width: 260px;
    height: 170px;
    background: linear-gradient(135deg, #fce7f3, #fbcfe8);
    border: 3px solid #d4af37;
    border-radius: 18px;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    cursor: pointer;
    box-shadow: 0 15px 35px rgba(0,0,0,0.5);
    margin: 16px auto;
    animation: sway 2.5s infinite;
  }}
  .letter-sheet {{
    width: 100%;
    background: #fffbeb;
    color: #1c1917;
    border: 2px solid #d4af37;
    border-radius: 18px;
    padding: 18px 15px;
    font-size: 16px;
    line-height: 1.85;
    text-align: left;
    box-shadow: 0 14px 35px rgba(0,0,0,0.5);
    white-space: pre-wrap;
    min-height: 170px;
  }}

  /* STEP 7: Tap Gift Box */
  .gift-tap-box {{
    font-size: 94px;
    cursor: pointer;
    user-select: none;
    margin: 14px 0;
  }}
  .tap-badge {{
    display: inline-block;
    background: var(--accent);
    color: #000;
    font-weight: 800;
    padding: 4px 14px;
    border-radius: 999px;
    font-size: 13px;
  }}
  .secret-final {{
    background: rgba(0,0,0,0.45);
    border: 1.5px solid var(--accent);
    border-radius: 16px;
    padding: 14px;
    margin-top: 12px;
    color: var(--accent2);
    font-size: 15.5px;
    line-height: 1.7;
  }}
  video {{ width: 100%; border-radius: 14px; margin-top: 10px; border: 1px solid var(--accent); }}
  .hidden {{ display: none !important; }}
  .err {{ color: #ff6b6b; font-size: 13px; margin-top: 8px; }}
</style>
</head>
<body>
<div class="particles" id="particles"></div>

<!-- 4-SONG SELECTION PLAYER DOCK -->
<div class="music-dock hidden" id="musicDock">
  <div class="music-header">
    <span id="nowPlayingLabel">🎵 Select a Song</span>
    <button class="song-btn" style="padding:4px 10px;" onclick="togglePlayPause()" id="playPauseBtn">⏸ Pause</button>
  </div>
  <div class="song-grid" id="songGrid"></div>
  <audio id="bgMusicPlayer" loop preload="auto"></audio>
</div>

<!-- STEP 0: HEART PADLOCK SCREEN -->
<div class="stage-card" id="stepLock" style="margin-top:30px;">
  <div class="heart-lock">🔐💖</div>
  <h2>Enter Passcode</h2>
  <p class="sub">Unlock your musical 3D surprise for {recipient}</p>
  <div class="pin-dots" id="pinDots"></div>
  <div class="keypad" id="keypad"></div>
  <div class="err" id="errMsg"></div>
</div>

<!-- STEP 1: OCCASION-ADAPTIVE 3D INTRO -->
<div class="stage-card hidden" id="step1">
  <div class="step-tag">✨ Special Surprise</div>
  <div class="coconut-scene">
    <div class="duck-hero">{hero_emoji}</div>
    <div class="mini-cake">{hero_prop}</div>
    <div class="coconut-shell"></div>
  </div>
  <h1>{occasion},<br>{recipient}! 🎉</h1>
  <p class="sub">Are you excited for what's next?</p>
  <button class="btn" onclick="goStep(2)">Yes, Show Me! 💖</button>
</div>

<!-- STEP 2: POP ALL 4 BALLOONS -->
<div class="stage-card hidden" id="step2">
  <div class="step-tag" id="balloonCount">0 / 4 Popped</div>
  <h2>Pop all 4 balloons 🎈</h2>
  <p class="sub">Tap each balloon to reveal a hidden message</p>
  <div class="balloon-grid" id="balloonGrid"></div>
  <button class="btn hidden" id="btnAfterBalloons" onclick="goStep(3)">Continue →</button>
</div>

<!-- STEP 3: OCCASION-ADAPTIVE WISH / CANDLE / LANTERN -->
<div class="stage-card hidden" id="step3">
  <div class="step-tag">{step3_tag}</div>
  <h2>{step3_title}</h2>
  <div class="cake-box">
    <span class="flame" id="candleFlame">{step3_icon_off}</span>
    <div class="big-cake">{step3_base}</div>
  </div>
  <p class="sub" id="candleSub">{step3_sub}</p>
  <button class="btn" id="blowBtn" onclick="completeStep3()">{step3_btn}</button>
  <button class="btn hidden" id="btnAfterCandle" onclick="goStep(4)">Next Surprise →</button>
</div>

<!-- STEP 4: ROSE BOUQUET -->
<div class="stage-card hidden" id="step4">
  <div class="step-tag">Just For You</div>
  <h2>Your Rose Bouquet 🌹</h2>
  <div class="bouquet-wrap">
    <div class="bouquet-center">💐</div>
    <div class="love-chip" style="top:14px;left:10px;">Forever yours 🤍</div>
    <div class="love-chip" style="top:18px;right:8px;">You make my world bright ✨</div>
    <div class="love-chip" style="top:120px;left:2px;">You are my sunshine ☀️</div>
    <div class="love-chip" style="bottom:32px;left:14px;">Lucky to have you 🥺</div>
    <div class="love-chip" style="bottom:25px;right:10px;">My favorite person 💕</div>
  </div>
  <button class="btn" onclick="goStep(5)">Continue →</button>
</div>

<!-- STEP 5: SWIPEABLE PHOTO CARDS -->
<div class="stage-card hidden" id="step5">
  <div class="step-tag" id="photoCounter">Photo 1</div>
  <h2>Some Sweet Moments 📸</h2>
  <p class="sub">Tap the photo card to view next memory</p>
  <div class="photo-stage" id="photoStage" onclick="nextPhoto()">
    <img id="activePhotoImg" src="">
    <div class="polaroid-cap" id="activePhotoCap"></div>
  </div>
  <div id="videoHolder"></div>
  <button class="btn" onclick="goStep(6)">Open My Letter 💌</button>
</div>

<!-- STEP 6: GOLDEN ENVELOPE & TYPEWRITER LETTER -->
<div class="stage-card hidden" id="step6">
  <div class="step-tag">From My Heart</div>
  <h2>A Message For You 💌</h2>
  <div class="envelope-card" id="envelopeCover" onclick="openTypewriterLetter()">
    <div style="font-size:52px;">✉️</div>
    <strong style="color:#9d174d;margin-top:8px;">Tap to Open Envelope</strong>
  </div>
  <div class="letter-sheet hidden" id="letterSheet" {dir_attr}></div>
  <button class="btn hidden" id="btnAfterLetter" onclick="goStep(7)">One Last Surprise →</button>
</div>

<!-- STEP 7: TAP GIFT BOX + SECRET MESSAGE + 1-CLICK QR DOWNLOAD -->
<div class="stage-card hidden" id="step7">
  <div class="step-tag">Final Keepsake</div>
  <h2>One Last Thing... 🎁</h2>
  <p class="sub" id="tapPrompt">Tap the gift box 3 times to unlock!</p>
  <div class="tap-badge" id="tapCounter">0 / 3 Taps</div>
  <div class="gift-tap-box" id="giftTapBox" onclick="tapGiftBox()">🎁</div>
  <div class="hidden" id="finalRevealBox">
    <div style="font-size:62px;">{final_trio}</div>
    <h2 style="margin-top:8px;">Lots of love for you ❤️</h2>
    <div class="secret-final hidden" id="secretFinalText" {dir_attr}></div>
    <div style="display:flex;gap:10px;justify-content:center;flex-wrap:wrap;">
      <button class="btn" onclick="goStep(1)">↻ Replay</button>
      <a class="btn" href="qr_card.png" download="{slug}_qr_card.png">⬇ Save QR Card</a>
    </div>
    <div style="margin-top:12px;font-size:11px;color:var(--muted);">Crafted with love by {BRAND_NAME}</div>
  </div>
</div>

<script>
const EXPIRY = new Date("{expiry_iso}");
const PAYLOAD = {payload_json_str};
const REPO_SONGS = {repo_songs_json};
const OCCASION_MODE = "{mode}";
let GIFT_DATA = null;
let enteredPin = "";
const PIN_LEN = 4;

// Floating Hearts
(function() {{
  const box = document.getElementById("particles");
  const icons = ["♥", "✦", "✨", "🌸"];
  for (let i = 0; i < 18; i++) {{
    const el = document.createElement("div");
    el.className = "particle";
    el.textContent = icons[i % icons.length];
    el.style.left = Math.random() * 100 + "%";
    el.style.fontSize = (13 + Math.random() * 14) + "px";
    el.style.animationDuration = (7 + Math.random() * 8) + "s";
    el.style.animationDelay = (Math.random() * 4) + "s";
    box.appendChild(el);
  }}
}})();

// ==========================================
// OCCASION-AWARE WELCOME CHIME + 4-SONG MP3 PLAYER
// ==========================================
let audioCtx = null;

function ensureAudio() {{
  if (!audioCtx) audioCtx = new (window.AudioContext || window.webkitAudioContext)();
  if (audioCtx.state === "suspended") audioCtx.resume();
}}

function playWelcomeMelody() {{
  try {{
    ensureAudio();
    const now = audioCtx.currentTime;
    const notes = OCCASION_MODE === "birthday" ? [
      [261.63, 0.0, 0.28], [261.63, 0.30, 0.28], [293.66, 0.62, 0.52],
      [261.63, 1.18, 0.52], [349.23, 1.74, 0.52], [329.63, 2.30, 0.90],
      [261.63, 3.30, 0.28], [261.63, 3.60, 0.28], [293.66, 3.92, 0.52],
      [261.63, 4.48, 0.52], [392.00, 5.04, 0.52], [349.23, 5.60, 0.95]
    ] : [
      [329.63, 0.0, 0.35], [392.00, 0.38, 0.35], [493.88, 0.76, 0.45],
      [523.25, 1.25, 0.65], [659.25, 1.95, 0.85], [783.99, 2.85, 1.10]
    ];
    notes.forEach(([freq, offset, dur]) => {{
      const osc = audioCtx.createOscillator();
      const gain = audioCtx.createGain();
      osc.type = "triangle";
      osc.frequency.setValueAtTime(freq, now + offset);
      gain.gain.setValueAtTime(0.001, now + offset);
      gain.gain.exponentialRampToValueAtTime(0.28, now + offset + 0.03);
      gain.gain.exponentialRampToValueAtTime(0.0001, now + offset + dur);
      osc.connect(gain);
      gain.connect(audioCtx.destination);
      osc.start(now + offset);
      osc.stop(now + offset + dur + 0.05);
    }});
    return OCCASION_MODE === "birthday" ? 6200 : 3800;
  }} catch (e) {{
    return 1000;
  }}
}}

function playFx(type) {{
  try {{
    ensureAudio();
    const now = audioCtx.currentTime;
    const fxMap = {{
      unlock: [523.25, 659.25, 783.99, 1046.5],
      pop: [780, 1180],
      sparkle: [587.33, 739.99, 880, 1174.66]
    }};
    const notes = fxMap[type] || fxMap.unlock;
    notes.forEach((f, i) => {{
      const osc = audioCtx.createOscillator();
      const g = audioCtx.createGain();
      osc.type = "sine";
      osc.frequency.setValueAtTime(f, now + i * 0.1);
      g.gain.setValueAtTime(0.001, now + i * 0.1);
      g.gain.exponentialRampToValueAtTime(0.22, now + i * 0.1 + 0.02);
      g.gain.exponentialRampToValueAtTime(0.0001, now + i * 0.1 + 0.4);
      osc.connect(g);
      g.connect(audioCtx.destination);
      osc.start(now + i * 0.1);
      osc.stop(now + i * 0.1 + 0.45);
    }});
  }} catch (e) {{}}
}}

function setupSongSelector(customAudios, defaultSongId) {{
  const dock = document.getElementById("musicDock");
  const grid = document.getElementById("songGrid");
  const player = document.getElementById("bgMusicPlayer");
  dock.classList.remove("hidden");
  grid.innerHTML = "";

  const songs = [];
  (customAudios || []).forEach((a, idx) => {{
    songs.push({{ id: "c" + idx, title: a.title, src: a.src }});
  }});
  REPO_SONGS.forEach((s) => {{
    if (songs.length < 4) songs.push(s);
  }});

  let activeBtn = null;
  songs.forEach((s, index) => {{
    const btn = document.createElement("button");
    btn.className = "song-btn";
    btn.textContent = "🎵 " + s.title;
    btn.onclick = () => {{
      document.querySelectorAll(".song-btn").forEach(b => b.classList.remove("active"));
      btn.classList.add("active");
      player.src = s.src || s.url;
      player.volume = 1.0;
      player.play().then(() => {{
        document.getElementById("nowPlayingLabel").textContent = "🎶 Playing: " + s.title;
        document.getElementById("playPauseBtn").textContent = "⏸ Pause";
      }}).catch(() => {{
        document.getElementById("nowPlayingLabel").textContent = "👉 Tap Play: " + s.title;
        document.getElementById("playPauseBtn").textContent = "▶ Play";
      }});
    }};
    grid.appendChild(btn);
    if (String(s.id) === String(defaultSongId) || (index === 0 && !activeBtn)) {{
      activeBtn = btn;
    }}
  }});

  const delay = playWelcomeMelody();
  if (activeBtn) {{
    setTimeout(() => activeBtn.click(), delay);
  }}
}}

function togglePlayPause() {{
  const player = document.getElementById("bgMusicPlayer");
  const btn = document.getElementById("playPauseBtn");
  if (!player.src) {{
    const first = document.querySelector("#songGrid .song-btn");
    if (first) first.click();
    return;
  }}
  if (player.paused) {{
    player.play();
    btn.textContent = "⏸ Pause";
  }} else {{
    player.pause();
    btn.textContent = "▶ Play";
  }}
}}

// ==========================================
// KEYPAD & DECRYPTION
// ==========================================
function renderKeypad() {{
  const dots = document.getElementById("pinDots");
  dots.innerHTML = "";
  for (let i = 0; i < PIN_LEN; i++) {{
    const d = document.createElement("div");
    d.className = "pin-box";
    d.textContent = enteredPin[i] ? "•" : "";
    dots.appendChild(d);
  }}
}}

(function buildKeypad() {{
  renderKeypad();
  const pad = document.getElementById("keypad");
  const keys = ["1","2","3","4","5","6","7","8","9","⌫","0","✓"];
  keys.forEach(k => {{
    const btn = document.createElement("button");
    btn.className = "key-btn";
    btn.textContent = k;
    btn.onclick = () => {{
      ensureAudio();
      if (k === "⌫") {{
        enteredPin = enteredPin.slice(0, -1);
        renderKeypad();
      }} else if (k === "✓") {{
        tryUnlock();
      }} else if (enteredPin.length < 8) {{
        enteredPin += k;
        renderKeypad();
        if (enteredPin.length === PIN_LEN) tryUnlock();
      }}
    }};
    pad.appendChild(btn);
  }});
}})();

function b64ToBytes(b64) {{
  const bin = atob(b64);
  const arr = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) arr[i] = bin.charCodeAt(i);
  return arr;
}}

async function tryUnlock() {{
  const err = document.getElementById("errMsg");
  err.textContent = "";
  try {{
    const salt = b64ToBytes(PAYLOAD.salt);
    const iv = b64ToBytes(PAYLOAD.iv);
    const cipher = b64ToBytes(PAYLOAD.data);
    const enc = new TextEncoder();
    const keyMat = await crypto.subtle.importKey("raw", enc.encode(enteredPin), "PBKDF2", false, ["deriveKey"]);
    const key = await crypto.subtle.deriveKey(
      {{ name: "PBKDF2", salt: salt, iterations: 100000, hash: "SHA-256" }},
      keyMat,
      {{ name: "AES-GCM", length: 256 }},
      false,
      ["decrypt"]
    );
    const plain = await crypto.subtle.decrypt({{ name: "AES-GCM", iv: iv }}, key, cipher);
    GIFT_DATA = JSON.parse(new TextDecoder().decode(plain));
    startExperience();
  }} catch (e) {{
    err.textContent = "Wrong passcode! Try again.";
    enteredPin = "";
    renderKeypad();
  }}
}}

function startExperience() {{
  setupSongSelector(GIFT_DATA.audios || [], GIFT_DATA.song || "1");
  setupBalloons();
  setupPhotos();
  goStep(1, true);
}}

function goStep(num, silent) {{
  document.querySelectorAll(".stage-card").forEach(c => c.classList.add("hidden"));
  document.getElementById("step" + num).classList.remove("hidden");
  if (!silent) playFx("sparkle");
  if (num === 3 && OCCASION_MODE === "birthday") startMicCandleListener();
}}

// STEP 2: 4 Balloons
let poppedCount = 0;
function setupBalloons() {{
  poppedCount = 0;
  document.getElementById("balloonCount").textContent = "0 / 4 Popped";
  document.getElementById("btnAfterBalloons").classList.add("hidden");
  const grid = document.getElementById("balloonGrid");
  grid.innerHTML = "";
  const items = [
    {{ word: "You", color: "#38bdf8" }},
    {{ word: "are", color: "#fb7185" }},
    {{ word: "so", color: "#34d399" }},
    {{ word: "special 💖", color: "#c084fc" }}
  ];
  items.forEach((it) => {{
    const slot = document.createElement("div");
    slot.className = "balloon-slot";
    slot.innerHTML = `<div class="balloon" style="background:${{it.color}};color:${{it.color}};">🎈</div>`;
    slot.onclick = () => {{
      if (slot.dataset.done) return;
      slot.dataset.done = "1";
      playFx("pop");
      slot.innerHTML = `<div class="revealed-word">${{it.word}}</div>`;
      poppedCount++;
      document.getElementById("balloonCount").textContent = `${{poppedCount}} / 4 Popped`;
      if (poppedCount === 4) {{
        document.getElementById("btnAfterBalloons").classList.remove("hidden");
      }}
    }};
    grid.appendChild(slot);
  }});
}}

// STEP 3: Occasion-Adaptive Action
let step3Done = false;
function completeStep3() {{
  if (step3Done) return;
  step3Done = true;
  playFx("sparkle");
  const flame = document.getElementById("candleFlame");
  if (OCCASION_MODE === "birthday") {{
    flame.classList.add("blown");
  }} else {{
    flame.classList.add("glowing");
  }}
  document.getElementById("candleSub").textContent = "{step3_done}";
  document.getElementById("blowBtn").classList.add("hidden");
  document.getElementById("btnAfterCandle").classList.remove("hidden");
}}

function startMicCandleListener() {{
  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) return;
  navigator.mediaDevices.getUserMedia({{ audio: true }}).then(stream => {{
    const ctx = new (window.AudioContext || window.webkitAudioContext)();
    const src = ctx.createMediaStreamSource(stream);
    const analyser = ctx.createAnalyser();
    analyser.fftSize = 256;
    src.connect(analyser);
    const data = new Uint8Array(analyser.frequencyBinCount);
    const check = setInterval(() => {{
      if (step3Done) {{
        clearInterval(check);
        stream.getTracks().forEach(t => t.stop());
        return;
      }}
      analyser.getByteFrequencyData(data);
      const avg = data.reduce((a, b) => a + b, 0) / data.length;
      if (avg > 58) completeStep3();
    }}, 150);
  }}).catch(() => {{}});
}}

// STEP 5: Swipeable Photo Cards
let photoIdx = 0;
function setupPhotos() {{
  const photos = (GIFT_DATA && GIFT_DATA.photos) || [];
  if (GIFT_DATA && GIFT_DATA.video) {{
    document.getElementById("videoHolder").innerHTML = `<video controls playsinline src="${{GIFT_DATA.video}}"></video>`;
  }}
  if (photos.length === 0) {{
    document.getElementById("photoStage").classList.add("hidden");
    return;
  }}
  photoIdx = 0;
  showPhoto(0);
}}

function showPhoto(i) {{
  const photos = GIFT_DATA.photos || [];
  const caps = GIFT_DATA.captions || [];
  if (!photos.length) return;
  photoIdx = i % photos.length;
  document.getElementById("activePhotoImg").src = photos[photoIdx];
  document.getElementById("activePhotoCap").textContent = caps[photoIdx] || `${{GIFT_DATA.occasion}} ✨`;
  document.getElementById("photoCounter").textContent = `Memory ${{photoIdx + 1}} of ${{photos.length}}`;
}}

function nextPhoto() {{
  playFx("pop");
  showPhoto(photoIdx + 1);
}}

// STEP 6: Envelope + Typewriter Letter
let letterOpened = false;
function openTypewriterLetter() {{
  if (letterOpened) return;
  letterOpened = true;
  playFx("sparkle");
  document.getElementById("envelopeCover").classList.add("hidden");
  const sheet = document.getElementById("letterSheet");
  sheet.classList.remove("hidden");
  const fullText = (GIFT_DATA && GIFT_DATA.letter) || "";
  let idx = 0;
  sheet.textContent = "";
  const timer = setInterval(() => {{
    sheet.textContent += fullText.charAt(idx);
    idx++;
    if (idx >= fullText.length) {{
      clearInterval(timer);
      document.getElementById("btnAfterLetter").classList.remove("hidden");
    }}
  }}, 28);
}}

// STEP 7: Tap Gift Box 3 Times + Secret Message
let giftTaps = 0;
function tapGiftBox() {{
  giftTaps++;
  playFx("pop");
  document.getElementById("tapCounter").textContent = `${{Math.min(3, giftTaps)}} / 3 Taps`;
  if (giftTaps >= 3) {{
    playFx("unlock");
    document.getElementById("giftTapBox").classList.add("hidden");
    document.getElementById("tapCounter").classList.add("hidden");
    document.getElementById("tapPrompt").classList.add("hidden");
    document.getElementById("finalRevealBox").classList.remove("hidden");
    if (GIFT_DATA && GIFT_DATA.secret) {{
      const sec = document.getElementById("secretFinalText");
      sec.classList.remove("hidden");
      sec.textContent = "🔐 Secret Note: " + GIFT_DATA.secret;
    }}
  }}
}}

window.addEventListener("DOMContentLoaded", () => {{
  if (new Date() > EXPIRY) {{
    document.getElementById("stepLock").innerHTML = "<h2>Link Expired</h2><p class='sub'>This keepsake link is no longer active.</p>";
    return;
  }}
  if (!PAYLOAD.encrypted) {{
    GIFT_DATA = PAYLOAD;
    startExperience();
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
        songs_help = "\n".join([f"• `Song: {s['id']}` → {s['title']}" for s in REPO_SONGS])
        help_msg = (
            "**Auto Empires QR Gift Bot — Smart Occasion & 4-Song Guide**\n"
            "Send photos (up to 15 JPG/PNG/HEIC) + optional custom MP3/MP4 with:\n"
            "```text\n"
            "Name: Client Name\n"
            "Occasion: Happy Wedding / Eid Mubarak / Love / Happy Birthday\n"
            "Theme: Rose\n"
            "PIN: 2110\n"
            "Song: 1\n"
            "Days: 45\n"
            "AI Letter: Urdu\n"
            "Secret: Your hidden secret message here\n"
            "Captions: Memory 1 | Memory 2\n"
            "```\n"
            f"**Built-in Songs:**\n{songs_help}\n"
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

    ensure_root_index()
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
        mode = detect_occasion_mode(order["occasion"])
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
            mode=mode,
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
            gift_folder=gift_folder,
        )

        pin_info = f"🔐 **PIN:** `{order['pin']}`" if order["pin"] else "🔓 **PIN:** None (Open Link)"
        songs_list_txt = " | ".join([f"{s['id']}: {s['title']}" for s in REPO_SONGS])
        reply_text = (
            f"✅ **Smart Interactive QR Gift Pack Ready for {order['name']}!**\n"
            f"🔗 **Live Link:** {gift_url}\n"
            f"📥 **Direct QR Card Download:** {gift_url}qr_card.png\n"
            f"{pin_info} | 🎭 **Mode:** `{mode.title()}` | 🎨 **Theme:** `{order['theme'].title()}`\n"
            f"🎵 **Available Songs:** {songs_list_txt}\n"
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
