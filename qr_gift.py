import os
import io
import re
import json
import time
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
    "User-Agent": "AutoEmpiresQRBot/2.0"
}

THEMES = {
    "rose": {
        "name": "Rose Romance",
        "bg": "#1a0812",
        "card": "#2b0d1e",
        "accent": "#ff4d8d",
        "accent2": "#ffb3c6",
        "text": "#fff0f5",
        "muted": "#d8a7b8",
        "qr_fg": (136, 14, 79),
        "qr_bg": (255, 245, 248),
        "banner_bg": (43, 13, 30),
        "banner_accent": (255, 77, 141),
        "banner_text": (255, 240, 245),
    },
    "gold": {
        "name": "Royal Gold",
        "bg": "#0f0d08",
        "card": "#1c180f",
        "accent": "#d4af37",
        "accent2": "#f7e7b4",
        "text": "#fdf8e8",
        "muted": "#cbb98a",
        "qr_fg": (120, 88, 12),
        "qr_bg": (255, 252, 240),
        "banner_bg": (24, 20, 12),
        "banner_accent": (212, 175, 55),
        "banner_text": (253, 248, 232),
    },
    "party": {
        "name": "Midnight Party",
        "bg": "#071124",
        "card": "#0e1e3d",
        "accent": "#38bdf8",
        "accent2": "#a5f3fc",
        "text": "#f0f9ff",
        "muted": "#93c5fd",
        "qr_fg": (12, 74, 110),
        "qr_bg": (240, 249, 255),
        "banner_bg": (14, 30, 61),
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
    msgs = r.json()
    return list(reversed(msgs))


def send_discord_message(content, files=None):
    url = f"https://discord.com/api/v10/channels/{CHANNEL_ID}/messages"
    if not files:
        r = requests.post(url, headers={**HEADERS, "Content-Type": "application/json"},
                          json={"content": content}, timeout=30)
        r.raise_for_status()
        return

    multipart = {}
    opened = []
    try:
        for idx, fpath in enumerate(files):
            fh = open(fpath, "rb")
            opened.append(fh)
            multipart[f"files[{idx}]"] = (os.path.basename(fpath), fh, "image/png")
        r = requests.post(url, headers=HEADERS, data={"payload_json": json.dumps({"content": content})},
                          files=multipart, timeout=60)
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
# AI LETTER GENERATOR (GEMINI -> GROQ FALLBACK)
# ==========================================
def generate_ai_letter(name, occasion, lang="English"):
    is_urdu = lang.lower().startswith("ur")
    if is_urdu:
        prompt = (
            f"Write a warm, emotional, heartfelt 3-4 line gift message in natural Urdu script "
            f"for '{name}' on the occasion of '{occasion}'. Keep it poetic, respectful, and touching. "
            f"Output ONLY the Urdu message without quotes or explanations."
        )
    else:
        prompt = (
            f"Write a warm, emotional, heartfelt 3-4 line keepsake gift letter in English "
            f"for '{name}' on the occasion of '{occasion}'. Keep it touching and memorable. "
            f"Output ONLY the message without quotes or explanations."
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
        return f"پیارے {name}، {occasion} کے اس خوبصورت موقع پر دعا ہے کہ آپ کی زندگی ہمیشہ خوشیوں، محبت اور مسکراہٹوں سے مہکتی رہے۔"
    return f"Dear {name}, wishing you endless joy, love, and unforgettable memories on your {occasion}. May every moment shine bright for you!"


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
        elif k in ("captions", "caption"):
            data["captions"] = [c.strip() for c in v.split("|") if c.strip()]

    return data


# ==========================================
# MEDIA PROCESSING & AES-256 ENCRYPTION
# ==========================================
def download_and_prepare_media(attachments):
    os.makedirs(TEMP_DIR, exist_ok=True)
    photos_b64 = []
    audio_b64 = ""
    audio_mime = "audio/mpeg"
    video_b64 = ""
    video_mime = "video/mp4"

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
        elif fname.endswith((".mp3", ".m4a", ".wav", ".ogg")) and not audio_b64:
            mime = "audio/mp4" if fname.endswith(".m4a") else "audio/mpeg"
            audio_mime = mime
            audio_b64 = f"data:{mime};base64," + base64.b64encode(raw_bytes).decode("ascii")
        elif fname.endswith((".mp4", ".mov", ".webm")) and not video_b64:
            video_mime = "video/mp4"
            video_b64 = f"data:{video_mime};base64," + base64.b64encode(raw_bytes).decode("ascii")

    return photos_b64, audio_b64, video_b64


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

    # 1. High-Res Styled QR Sticker
    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_H,
        box_size=14,
        border=3,
    )
    qr.add_data(gift_url)
    qr.make(fit=True)
    qr_img = qr.make_image(fill_color=th["qr_fg"], back_color=th["qr_bg"]).convert("RGBA")

    # Center emblem badge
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

    # 2. Front Card (1080x1350)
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

    # 3. Back Instruction & Passcode Card (1080x1350)
    back = Image.new("RGB", (W, H), th["banner_bg"])
    db = ImageDraw.Draw(back)
    db.rectangle((36, 36, W - 36, H - 36), outline=th["banner_accent"], width=6)

    db.text((W // 2, 170), "HOW TO UNLOCK YOUR GIFT", fill=th["banner_accent"], font=f_title, anchor="mm")
    steps = [
        "1. Open your phone camera & scan the QR code",
        "2. Enter your secret passcode on the lock screen" if has_pin else "2. Tap the link to open your keepsake",
        "3. Turn up volume & enjoy the experience",
    ]
    y_pos = 310
    for st in steps:
        db.text((W // 2, y_pos), st, fill=th["banner_text"], font=f_sub, anchor="mm")
        y_pos += 75

    # Passcode write-in box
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
# HTML KEEPSAKE PAGE BUILDER (WITH AES-256)
# ==========================================
def build_gift_html(slug, recipient, occasion, theme_key, expiry_iso, payload_json_str, is_encrypted, is_urdu):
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
    background: var(--bg);
    color: var(--text);
    min-height: 100vh;
    display: flex;
    flex-direction: column;
    align-items: center;
    padding: 20px;
  }}
  .container {{
    width: 100%;
    max-width: 680px;
    background: var(--card);
    border: 1px solid var(--accent);
    border-radius: 24px;
    padding: 28px 22px;
    box-shadow: 0 20px 50px rgba(0,0,0,0.6);
    text-align: center;
  }}
  .badge {{
    display: inline-block;
    padding: 6px 16px;
    border-radius: 999px;
    border: 1px solid var(--accent);
    color: var(--accent2);
    font-size: 13px;
    letter-spacing: 1.5px;
    text-transform: uppercase;
    margin-bottom: 12px;
  }}
  h1 {{ font-size: 28px; color: var(--accent); margin-bottom: 8px; }}
  .sub {{ color: var(--muted); font-size: 15px; margin-bottom: 22px; }}
  input[type="password"] {{
    width: 80%;
    max-width: 280px;
    padding: 14px;
    font-size: 22px;
    text-align: center;
    letter-spacing: 6px;
    border-radius: 14px;
    border: 2px solid var(--accent);
    background: var(--bg);
    color: var(--text);
    margin-bottom: 16px;
  }}
  button {{
    background: var(--accent);
    color: #000;
    font-weight: 700;
    border: none;
    padding: 13px 30px;
    border-radius: 14px;
    font-size: 16px;
    cursor: pointer;
  }}
  .letter {{
    background: rgba(0,0,0,0.28);
    border-left: 4px solid var(--accent);
    padding: 18px;
    border-radius: 14px;
    font-size: 18px;
    line-height: 1.8;
    margin: 20px 0;
    white-space: pre-wrap;
  }}
  .gallery {{
    display: grid;
    grid-template-columns: 1fr;
    gap: 18px;
    margin-top: 20px;
  }}
  .photo-card {{
    background: rgba(0,0,0,0.3);
    border-radius: 16px;
    overflow: hidden;
    border: 1px solid rgba(255,255,255,0.1);
  }}
  .photo-card img {{ width: 100%; display: block; }}
  .caption {{ padding: 12px; color: var(--accent2); font-size: 15px; }}
  audio, video {{ width: 100%; border-radius: 14px; margin-top: 16px; }}
  .footer {{ margin-top: 28px; font-size: 12px; color: var(--muted); }}
  .hidden {{ display: none; }}
  .err {{ color: #ff6b6b; margin-top: 10px; font-size: 14px; }}
</style>
</head>
<body>
<div class="container" id="lockBox">
  <div class="badge">{occasion}</div>
  <h1>For {recipient}</h1>
  <p class="sub">Enter your secret passcode to unlock this keepsake</p>
  <input type="password" id="pinInput" maxlength="8" inputmode="numeric" placeholder="••••">
  <br>
  <button onclick="unlockGift()">Unlock Keepsake</button>
  <div class="err" id="errMsg"></div>
</div>

<div class="container hidden" id="giftBox">
  <div class="badge">{occasion}</div>
  <h1>For {recipient}</h1>
  <div id="mediaAudio"></div>
  <div class="letter" id="letterText" {dir_attr}></div>
  <div id="mediaVideo"></div>
  <div class="gallery" id="photoGallery"></div>
  <div class="footer">Crafted with love by {BRAND_NAME}</div>
</div>

<script>
const EXPIRY = new Date("{expiry_iso}");
const PAYLOAD = {payload_json_str};

function b64ToBytes(b64) {{
  const bin = atob(b64);
  const arr = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) arr[i] = bin.charCodeAt(i);
  return arr;
}}

function renderContent(data) {{
  document.getElementById("lockBox").classList.add("hidden");
  document.getElementById("giftBox").classList.remove("hidden");
  document.getElementById("letterText").textContent = data.letter || "";

  if (data.audio) {{
    document.getElementById("mediaAudio").innerHTML =
      `<audio controls autoplay loop src="${{data.audio}}"></audio>`;
  }}
  if (data.video) {{
    document.getElementById("mediaVideo").innerHTML =
      `<video controls playsinline src="${{data.video}}"></video>`;
  }}
  const gal = document.getElementById("photoGallery");
  gal.innerHTML = "";
  (data.photos || []).forEach((src, i) => {{
    const cap = (data.captions && data.captions[i]) ? data.captions[i] : "";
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
            "**Auto Empires QR Gift Bot — Guide**\n"
            "Send photos (up to 15 JPG/PNG/HEIC) + optional MP3/MP4 with:\n"
            "```text\n"
            "Name: Client Name\n"
            "Occasion: Happy Birthday\n"
            "Theme: Rose\n"
            "PIN: 1234\n"
            "Days: 45\n"
            "AI Letter: Urdu\n"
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

        # 1. Check Admin Commands
        if content.startswith("!"):
            if handle_admin_command(content, state):
                add_reaction(mid)
                processed.add(mid)
            continue

        # 2. Check Order Message
        if "name:" not in content.lower():
            continue

        order = parse_order(content)
        if not order["name"]:
            continue

        photos, audio_b64, video_b64 = download_and_prepare_media(attachments)
        if not photos and not video_b64:
            send_discord_message(
                f"⚠️ **{order['name']}** ke order ke saath koi photo ya video attach nahi thi! "
                f"Kam az kam 1 photo attach kar ke dubara bhejein."
            )
            processed.add(mid)
            continue

        slug = make_slug(order["name"])
        is_urdu = False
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
            "photos": photos,
            "captions": order["captions"],
            "audio": audio_b64,
            "video": video_b64,
        }

        if order["pin"]:
            final_payload = encrypt_payload(payload_data, order["pin"])
            is_enc = True
        else:
            final_payload = payload_data
            is_enc = False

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
            is_encrypted=is_enc,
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
            has_pin=is_enc,
            slug=slug,
        )

        pin_info = f"🔐 **PIN:** `{order['pin']}`" if is_enc else "🔓 **PIN:** None (Open Link)"
        reply_text = (
            f"✅ **QR Gift Pack Ready for {order['name']}!**\n"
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
