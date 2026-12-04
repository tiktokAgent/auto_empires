import os
import re
import json
import time
import base64
import shutil
import secrets
import string
import requests
import qrcode
from io import BytesIO
from PIL import Image, ImageDraw, ImageFont
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

PROCESSED_FILE = "processed_qr_orders.json"
DEFAULT_EXPIRY_DAYS = 45
MAX_PHOTOS = 15

THEMES = {
    "rose": {
        "bg": "linear-gradient(180deg, #ffe4ec 0%, #ffd1e0 48%, #ffc2d6 100%)",
        "lock_bg": "radial-gradient(circle at top, #591c38 0%, #2a0a18 85%)",
        "text": "#7a1c42",
        "accent": "#ec4899",
        "accent_dark": "#b81d58",
        "card_bg": "#2a0a18",
        "card_border": "#f472b6",
        "badge_char": "❤",
        "center_emoji": "💐",
        "words": ["You", "are", "so", "special"],
        "tags": [
            "Forever yours 🤍", "You make my world beautiful",
            "You are my sunshine ☀️", "I'm lucky to have you 🥺",
            "You are my favorite person 💕"
        ],
    },
    "gold": {
        "bg": "linear-gradient(180deg, #1e1b18 0%, #110f0d 55%, #090807 100%)",
        "lock_bg": "radial-gradient(circle at top, #3b2a10 0%, #0d0a06 85%)",
        "text": "#fef3c7",
        "accent": "#f59e0b",
        "accent_dark": "#fbbf24",
        "card_bg": "#110f0d",
        "card_border": "#fbbf24",
        "badge_char": "★",
        "center_emoji": "👑",
        "words": ["May", "Allah", "Bless", "You"],
        "tags": [
            "Endless Barakah ✨", "Prayers & Duas Always 🤲",
            "Shining Bright 🌟", "Cherished Forever 💛",
            "Pure Joy & Peace 🌙"
        ],
    },
    "party": {
        "bg": "linear-gradient(180deg, #17203a 0%, #0f172a 55%, #070b14 100%)",
        "lock_bg": "radial-gradient(circle at top, #1e3a8a 0%, #070b14 85%)",
        "text": "#f8fafc",
        "accent": "#38bdf8",
        "accent_dark": "#fbbf24",
        "card_bg": "#0b1120",
        "card_border": "#38bdf8",
        "badge_char": "✦",
        "center_emoji": "🏆",
        "words": ["You", "Did", "It", "Legend!"],
        "tags": [
            "Unstoppable Rise 🚀", "Milestone Unlocked 🔥",
            "Proud of You ⭐", "Big Wins Ahead 🥂",
            "Celebrate Today 🎉"
        ],
    },
}


def load_processed():
    if os.path.exists(PROCESSED_FILE):
        try:
            with open(PROCESSED_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, list):
                    return data
        except Exception:
            pass
    return []


def save_processed(ids):
    with open(PROCESSED_FILE, "w", encoding="utf-8") as f:
        json.dump(ids[-300:], f, indent=2)


def cleanup_expired_gifts(now_ts):
    if not os.path.exists("gifts"):
        return
    for folder in os.listdir("gifts"):
        gdir = os.path.join("gifts", folder)
        meta_file = os.path.join(gdir, "meta.json")
        if os.path.isdir(gdir) and os.path.exists(meta_file):
            try:
                with open(meta_file, "r", encoding="utf-8") as f:
                    meta = json.load(f)
                if now_ts > int(meta.get("expires_ts", now_ts + 86400)):
                    shutil.rmtree(gdir, ignore_errors=True)
            except Exception:
                pass


def ensure_portfolio_index():
    wa_num = re.sub(r"[^0-9]", "", os.getenv("WHATSAPP_NUMBER", ""))
    wa_link = f"https://wa.me/{wa_num}?text=Hi!%20I%20want%20to%20order%20a%20Custom%20QR%20Gift%20Card" if wa_num else "#order"
    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>BABA JI DESIGNER — Custom Interactive QR Keepsakes</title>
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{ font-family: 'Segoe UI', system-ui, sans-serif; background: #090d16; color: #f8fafc; text-align: center; padding: 36px 18px 70px; }}
  .wrap {{ max-width: 560px; margin: 0 auto; }}
  .pill {{ display: inline-block; padding: 6px 16px; border-radius: 999px; background: rgba(251,191,36,0.14); border: 1px solid rgba(251,191,36,0.45); color: #fbbf24; font-size: 12px; letter-spacing: 1.5px; text-transform: uppercase; margin-bottom: 14px; }}
  h1 {{ font-size: 2.1rem; line-height: 1.2; background: linear-gradient(135deg, #fde68a, #f59e0b); -webkit-background-clip: text; -webkit-text-fill-color: transparent; margin-bottom: 12px; }}
  p.lead {{ color: #94a3b8; line-height: 1.6; margin-bottom: 26px; font-size: 1rem; }}
  .grid {{ display: grid; grid-template-columns: 1fr 1fr; gap: 12px; text-align: left; margin-bottom: 28px; }}
  .card {{ background: #111827; border: 1px solid #1f2937; border-radius: 16px; padding: 16px; }}
  .card h3 {{ color: #fde68a; font-size: 0.95rem; margin-bottom: 6px; }}
  .card p {{ color: #9ca3af; font-size: 0.83rem; line-height: 1.45; }}
  .cta {{ display: inline-block; background: linear-gradient(135deg, #fbbf24, #d97706); color: #090d16; font-weight: 700; padding: 14px 30px; border-radius: 999px; text-decoration: none; font-size: 1rem; box-shadow: 0 10px 25px rgba(245,158,11,0.35); }}
</style>
</head>
<body>
<div class="wrap">
  <div class="pill">BABA JI DESIGNER • DIGITAL KEEPSAKE STUDIO</div>
  <h1>Turn Memories Into a Secret Scannable QR Gift</h1>
  <p class="lead">Full AES-256 encrypted interactive web experiences for Birthdays, Weddings, Eid, Anniversaries &amp; Milestones—ready to print on cards, mugs, or gift boxes.</p>
  <div class="grid">
    <div class="card"><h3>🔒 Full Media Encryption</h3><p>Photos, audio &amp; messages are AES-256 encrypted—nothing opens without your secret PIN.</p></div>
    <div class="card"><h3>🎂 Interactive Mini-Games</h3><p>Pop balloons, blow out the candle via phone mic, and tap the 3D gift box.</p></div>
    <div class="card"><h3>🎵 Custom Song / Voice Note</h3><p>Embed your own encrypted voice message or favorite song alongside swipeable photo cards.</p></div>
    <div class="card"><h3>🛡️ 45-Day Auto Privacy</h3><p>Temporary private hosting automatically deletes all files after 45 days.</p></div>
  </div>
  <a class="cta" href="{wa_link}">✨ Order Your Custom QR Gift</a>
</div>
</body>
</html>"""
    with open("index.html", "w", encoding="utf-8") as f:
        f.write(html)


def slugify(text):
    clean = re.sub(r"[^a-zA-Z0-9]+", "-", (text or "gift").lower()).strip("-")
    rand_id = "".join(secrets.choice(string.ascii_lowercase + string.digits) for _ in range(6))
    return f"{clean[:22]}-{rand_id}" if clean else f"gift-{rand_id}"


def detect_theme(theme_input, occasion):
    t = (theme_input or "").lower().strip()
    if t in THEMES:
        return t
    occ = (occasion or "").lower()
    if any(w in occ for w in ("eid", "nikah", "wedding", "shadi", "anniversary", "royal", "gold", "business")):
        return "gold"
    if any(w in occ for w in ("party", "million", "views", "subscribers", "graduation", "success", "congrat")):
        return "party"
    return "rose"


def parse_order_text(raw_text):
    text = (raw_text or "").strip()
    names = ""
    occasion = "Happy Birthday"
    pin_code = ""
    song_url = ""
    message = ""
    theme_raw = ""
    expiry_days = DEFAULT_EXPIRY_DAYS

    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    unmatched = []
    for ln in lines:
        m_name = re.match(r"^(?:names?|couple|to)\s*[:=\-]\s*(.+)$", ln, flags=re.IGNORECASE)
        m_occ = re.match(r"^(?:occasion|title|event)\s*[:=\-]\s*(.+)$", ln, flags=re.IGNORECASE)
        m_pin = re.match(r"^(?:pin|code|passcode|password|pass)\s*[:=\-\s]\s*([0-9]{4,8})$", ln, flags=re.IGNORECASE)
        m_song = re.match(r"^(?:song|music|link)\s*[:=\-]\s*(.+)$", ln, flags=re.IGNORECASE)
        m_msg = re.match(r"^(?:message|msg|note|letter)\s*[:=\-]\s*(.+)$", ln, flags=re.IGNORECASE)
        m_thm = re.match(r"^(?:theme|style)\s*[:=\-]\s*(.+)$", ln, flags=re.IGNORECASE)
        m_days = re.match(r"^(?:days|expiry|life)\s*[:=\-]\s*(\d{1,3})$", ln, flags=re.IGNORECASE)

        if m_name:
            names = m_name.group(1).strip()
        elif m_occ:
            occasion = m_occ.group(1).strip()
        elif m_pin:
            pin_code = m_pin.group(1).strip()
        elif m_song:
            song_url = m_song.group(1).strip()
        elif m_msg:
            message = m_msg.group(1).strip()
        elif m_thm:
            theme_raw = m_thm.group(1).strip()
        elif m_days:
            expiry_days = max(1, min(365, int(m_days.group(1))))
        elif re.fullmatch(r"\d{4,8}", ln) and not pin_code:
            pin_code = ln
        else:
            unmatched.append(ln)

    if not names and "|" in text:
        parts = [p.strip() for p in text.split("|")]
        if len(parts) >= 2:
            names = parts[0]
            occasion = parts[1] or occasion
            if len(parts) == 3:
                message = parts[2]
            elif len(parts) >= 4:
                pin_code = re.sub(r"[^0-9]", "", parts[2])[:8]
                message = " | ".join(parts[3:])

    if not names and unmatched:
        names = unmatched[0][:40]
        if len(unmatched) > 1 and not message:
            message = "\n".join(unmatched[1:])
    elif unmatched and not message:
        message = "\n".join(unmatched)

    if not message:
        message = (
            "You are truly special, deeply appreciated, and unforgettable. "
            "Every moment shared with you is a treasure. Wishing you endless joy, "
            "blessings, and success today and always!"
        )

    theme_key = detect_theme(theme_raw, occasion)
    return names.strip(), occasion.strip(), pin_code.strip(), song_url.strip(), message.strip(), theme_key, expiry_days


def derive_aesgcm(pin_code):
    salt = os.urandom(16)
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=100000)
    key = kdf.derive(pin_code.encode("utf-8"))
    return salt, AESGCM(key)


def encrypt_blob(raw_bytes, aesgcm):
    iv = os.urandom(12)
    return iv + aesgcm.encrypt(iv, raw_bytes, None)


def download_and_secure_attachments(attachments, gift_dir, aesgcm=None):
    saved_photos = []
    saved_audio = ""
    audio_mime = "audio/mpeg"
    mime_map = {
        ".mp3": "audio/mpeg",
        ".m4a": "audio/mp4",
        ".wav": "audio/wav",
        ".ogg": "audio/ogg",
        ".aac": "audio/aac",
    }

    for att in (attachments or [])[:MAX_PHOTOS + 2]:
        url = att.get("url") or ""
        fname = (att.get("filename") or "").lower()
        ctype = (att.get("content_type") or "").lower()
        size = int(att.get("size") or 0)
        if not url or size > 25 * 1024 * 1024:
            continue

        is_audio = ctype.startswith("audio/") or any(fname.endswith(ext) for ext in mime_map)
        if is_audio and not saved_audio:
            ext = os.path.splitext(fname)[1]
            if ext not in mime_map:
                ext = ".mp3"
            audio_mime = mime_map[ext]
            try:
                r = requests.get(url, timeout=40)
                if r.status_code == 200 and len(r.content) > 1000:
                    if aesgcm:
                        audio_name = f"aud_{secrets.token_hex(8)}.enc"
                        with open(os.path.join(gift_dir, audio_name), "wb") as af:
                            af.write(encrypt_blob(r.content, aesgcm))
                    else:
                        audio_name = f"voice_song{ext}"
                        with open(os.path.join(gift_dir, audio_name), "wb") as af:
                            af.write(r.content)
                    saved_audio = audio_name
            except Exception as e:
                print("Audio download skip:", e)
            continue

        if len(saved_photos) >= MAX_PHOTOS:
            continue

        for attempt in range(2):
            try:
                r = requests.get(url, timeout=35)
                if r.status_code == 200 and len(r.content) > 500:
                    img = Image.open(BytesIO(r.content)).convert("RGB")
                    img.thumbnail((1200, 1600), Image.Resampling.LANCZOS)
                    buf = BytesIO()
                    img.save(buf, format="JPEG", quality=85, optimize=True)
                    jpg_bytes = buf.getvalue()
                    if aesgcm:
                        out_name = f"img_{secrets.token_hex(8)}.enc"
                        with open(os.path.join(gift_dir, out_name), "wb") as pf:
                            pf.write(encrypt_blob(jpg_bytes, aesgcm))
                    else:
                        out_name = f"img_{secrets.token_hex(8)}.jpg"
                        with open(os.path.join(gift_dir, out_name), "wb") as pf:
                            pf.write(jpg_bytes)
                    saved_photos.append(out_name)
                    break
            except Exception as e:
                print(f"Photo retry {attempt + 1}:", e)
                time.sleep(1.0)

    return saved_photos, saved_audio, audio_mime


def build_gift_html(names, occasion, message, pin_code, song_url, audio_file, audio_mime, photo_files, theme_key, expiry_days, expires_ts, build_ts, salt=None, aesgcm=None):
    th = THEMES[theme_key]
    secret_obj = {
        "message": message,
        "photos": photo_files,
        "song": song_url,
        "audio_file": audio_file,
        "audio_mime": audio_mime,
    }
    if pin_code and salt is not None and aesgcm is not None:
        raw_bytes = json.dumps(secret_obj).encode("utf-8")
        iv = os.urandom(12)
        ct = aesgcm.encrypt(iv, raw_bytes, None)
        sec_block = {
            "encrypted": True,
            "media_encrypted": True,
            "pin_len": len(pin_code),
            "salt": base64.b64encode(salt).decode("ascii"),
            "iv": base64.b64encode(iv).decode("ascii"),
            "ct": base64.b64encode(ct).decode("ascii"),
        }
    else:
        sec_block = {"encrypted": False, "media_encrypted": False, "pin_len": 4, "payload": secret_obj}

    cfg = json.dumps({
        "names": names,
        "occasion": occasion,
        "expires_ts": expires_ts,
        "v": build_ts,
        **sec_block,
    })

    w0, w1, w2, w3 = th["words"]
    t0, t1, t2, t3, t4 = th["tags"]

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no" />
<meta name="robots" content="noindex, nofollow, noarchive" />
<meta http-equiv="Cache-Control" content="no-cache, no-store, must-revalidate" />
<title>{occasion}, {names}</title>
<style>
  @import url('https://fonts.googleapis.com/css2?family=Playfair+Display:ital,wght@0,600;0,700;1,600&family=Poppins:wght@400;500;600;700&display=swap');
  * {{ box-sizing: border-box; margin: 0; padding: 0; -webkit-tap-highlight-color: transparent; }}
  body {{
    font-family: 'Poppins', system-ui, sans-serif;
    background: {th['bg']};
    color: {th['text']}; min-height: 100vh; overflow-x: hidden; text-align: center;
  }}
  canvas#fx {{ position: fixed; inset: 0; width: 100%; height: 100%; pointer-events: none; z-index: 1; }}
  .topbar {{
    position: fixed; top: 12px; left: 14px; right: 14px; z-index: 30;
    display: flex; justify-content: space-between; align-items: center; pointer-events: none;
  }}
  .pill-btn {{
    pointer-events: auto; background: rgba(255,255,255,0.92); color: #111827;
    border: 1px solid rgba(0,0,0,0.12); border-radius: 999px; padding: 7px 14px;
    font-size: 13px; font-weight: 600; cursor: pointer; box-shadow: 0 4px 14px rgba(0,0,0,0.15);
  }}
  .screen {{
    display: none; position: relative; z-index: 5; max-width: 440px; min-height: 100vh;
    margin: 0 auto; padding: 66px 20px 36px; flex-direction: column; align-items: center; justify-content: center;
    animation: fadeUp 0.55s ease;
  }}
  .screen.active {{ display: flex; }}
  @keyframes fadeUp {{ from {{ opacity: 0; transform: translateY(14px); }} to {{ opacity: 1; transform: translateY(0); }} }}
  .script-title {{
    font-family: 'Playfair Display', Georgia, serif; font-style: italic;
    color: {th['accent_dark']}; font-size: 2.05rem; line-height: 1.25; margin-bottom: 12px;
  }}
  .sub-text {{ opacity: 0.88; font-size: 0.95rem; margin-bottom: 18px; }}
  .cta-btn {{
    background: {th['accent']}; color: #fff; border: none;
    border-radius: 999px; padding: 13px 32px; font-size: 1rem; font-weight: 600;
    cursor: pointer; box-shadow: 0 10px 24px rgba(0,0,0,0.28); margin-top: 14px;
  }}
  #lockScreen {{
    position: fixed; inset: 0; z-index: 60;
    background: {th['lock_bg']};
    color: #fff; display: none; flex-direction: column; align-items: center; justify-content: center; padding: 24px;
  }}
  .padlock-icon {{ font-size: 56px; margin-bottom: 8px; }}
  .pin-boxes {{ display: flex; gap: 10px; margin: 16px 0 8px; }}
  .pin-box {{
    width: 46px; height: 52px; border-radius: 12px; background: rgba(255,255,255,0.12);
    border: 2px solid {th['accent']}; display: flex; align-items: center; justify-content: center;
    font-size: 1.5rem; font-weight: 700; color: #fff;
  }}
  .keypad {{ display: grid; grid-template-columns: repeat(3, 68px); gap: 12px; margin-top: 18px; }}
  .key-btn {{
    height: 58px; border-radius: 50%; border: 1.5px solid rgba(255,255,255,0.35);
    background: rgba(255,255,255,0.1); color: #fff; font-size: 1.35rem; font-weight: 600; cursor: pointer;
  }}
  .key-btn:active {{ background: {th['accent']}; }}
  .balloon-grid {{ display: grid; grid-template-columns: repeat(2, 130px); gap: 22px; margin: 16px 0; }}
  .balloon-slot {{ height: 150px; display: flex; align-items: center; justify-content: center; position: relative; cursor: pointer; }}
  .balloon {{
    width: 92px; height: 112px; border-radius: 50% 50% 48% 48%; position: relative;
    box-shadow: inset -10px -12px 20px rgba(0,0,0,0.15), 0 12px 22px rgba(0,0,0,0.2);
    animation: floatB 2.6s ease-in-out infinite alternate; transition: transform 0.25s, opacity 0.25s;
  }}
  @keyframes floatB {{ from {{ transform: translateY(0); }} to {{ transform: translateY(-10px); }} }}
  .balloon-word {{
    font-family: 'Playfair Display', serif; font-style: italic; font-size: 1.55rem; font-weight: 700;
    color: {th['accent_dark']}; opacity: 0; transform: scale(0.6); transition: all 0.35s ease;
  }}
  .balloon-slot.popped .balloon {{ transform: scale(1.4); opacity: 0; pointer-events: none; }}
  .balloon-slot.popped .balloon-word {{ opacity: 1; transform: scale(1); position: absolute; }}
  .cake-wrap {{ position: relative; width: 210px; height: 190px; margin: 14px auto; cursor: pointer; }}
  .candle {{
    width: 14px; height: 54px; background: repeating-linear-gradient(45deg, #fff, #fff 6px, #f43f5e 6px, #f43f5e 12px);
    border-radius: 6px; margin: 0 auto; position: relative; top: 34px;
  }}
  .flame {{
    width: 20px; height: 30px; background: radial-gradient(circle at bottom, #fef08a, #f97316 65%, #ef4444);
    border-radius: 50% 50% 50% 50% / 60% 60% 40% 40%; position: absolute; top: -32px; left: -3px;
    box-shadow: 0 0 22px #fbbf24; animation: flicker 0.25s infinite alternate;
  }}
  @keyframes flicker {{ from {{ transform: scale(1) rotate(-2deg); }} to {{ transform: scale(1.08) rotate(2deg); }} }}
  .cake-body {{
    width: 190px; height: 84px; background: linear-gradient(180deg, #fff1f2 0%, #fda4af 35%, #fb7185 100%);
    border-radius: 18px 18px 12px 12px; margin: 34px auto 0; box-shadow: 0 14px 28px rgba(0,0,0,0.22);
    border-top: 14px solid #ffffff;
  }}
  .bouquet-stage {{ position: relative; width: 100%; max-width: 380px; min-height: 330px; margin: 8px auto; display: flex; align-items: center; justify-content: center; }}
  .bouquet-center {{ font-size: 120px; z-index: 2; }}
  .love-tag {{
    position: absolute; background: rgba(255,255,255,0.94); color: #111827;
    padding: 7px 12px; border-radius: 14px; font-size: 11.5px; font-weight: 600;
    box-shadow: 0 6px 16px rgba(0,0,0,0.18); max-width: 145px; z-index: 3;
  }}
  .polaroid {{
    width: 100%; max-width: 330px; background: #fff; padding: 14px 14px 22px; border-radius: 16px;
    box-shadow: 0 18px 38px rgba(0,0,0,0.28); margin: 10px auto; touch-action: pan-y;
  }}
  .polaroid img {{ width: 100%; aspect-ratio: 3 / 4; object-fit: cover; border-radius: 10px; }}
  .polaroid-cap {{ font-family: 'Playfair Display', serif; font-style: italic; font-size: 1.25rem; color: #111827; margin-top: 12px; }}
  .nav-row {{ display: flex; gap: 12px; justify-content: center; margin-top: 12px; }}
  .env-card {{
    width: 280px; height: 185px; background: linear-gradient(145deg, #fff, #f3f4f6);
    border: 2.5px solid {th['accent']}; border-radius: 16px; cursor: pointer;
    box-shadow: 0 16px 34px rgba(0,0,0,0.25); display: flex; flex-direction: column;
    align-items: center; justify-content: center; margin: 16px auto; color: #111827;
  }}
  .letter-sheet {{
    display: none; width: 100%; background: #fffdf9; border: 1.5px solid {th['accent']}; border-radius: 18px;
    padding: 22px 18px; text-align: left; box-shadow: 0 16px 36px rgba(0,0,0,0.25);
    font-family: 'Playfair Display', Georgia, serif; font-style: italic; font-size: 1.05rem;
    line-height: 1.75; color: #1f2937; min-height: 240px;
  }}
  .letter-sheet.open {{ display: block; }}
  .gift-box {{ font-size: 110px; cursor: pointer; user-select: none; margin: 14px 0; }}
  .tap-badge {{
    display: inline-flex; align-items: center; justify-content: center; width: 34px; height: 34px;
    border-radius: 50%; background: {th['accent']}; color: #fff; font-weight: 700;
  }}
  .final-card {{
    display: none; background: rgba(255,255,255,0.95); color: #111827; border-radius: 22px; padding: 24px 18px;
    box-shadow: 0 18px 40px rgba(0,0,0,0.3); border: 2px solid {th['accent']}; width: 100%;
  }}
</style>
</head>
<body>
<canvas id="fx"></canvas>
<audio id="customAudio" loop preload="auto"></audio>

<div class="topbar">
  <button class="pill-btn" id="backBtn" onclick="prevStep()" style="visibility:hidden;">← Back</button>
  <span class="pill-btn" id="stepCounter" style="display:none;">0/4</span>
  <button class="pill-btn" id="musicBtn" onclick="toggleMusic()">🎵 Music</button>
</div>

<div id="expiredScreen" class="screen">
  <div class="script-title">This Keepsake Has Expired</div>
  <p class="sub-text">For privacy, temporary gift pages automatically close after {expiry_days} days.</p>
</div>

<div id="lockScreen">
  <div class="padlock-icon">🔒✨</div>
  <div style="letter-spacing:2px;font-size:12px;opacity:0.85;font-weight:600;">ENTER PASSCODE</div>
  <div class="pin-boxes" id="pinBoxes"></div>
  <p id="lockSub" style="opacity:0.85;font-size:0.85rem;">End-to-End AES-256 Encrypted Keepsake</p>
  <p id="pinErr" style="color:#fda4af;font-size:0.85rem;min-height:20px;margin-top:4px;"></p>
  <div class="keypad">
    <button class="key-btn" onclick="pressDigit('1')">1</button>
    <button class="key-btn" onclick="pressDigit('2')">2</button>
    <button class="key-btn" onclick="pressDigit('3')">3</button>
    <button class="key-btn" onclick="pressDigit('4')">4</button>
    <button class="key-btn" onclick="pressDigit('5')">5</button>
    <button class="key-btn" onclick="pressDigit('6')">6</button>
    <button class="key-btn" onclick="pressDigit('7')">7</button>
    <button class="key-btn" onclick="pressDigit('8')">8</button>
    <button class="key-btn" onclick="pressDigit('9')">9</button>
    <button class="key-btn" onclick="clearPin()" style="font-size:0.95rem;">Clear</button>
    <button class="key-btn" onclick="pressDigit('0')">0</button>
    <button class="key-btn" onclick="delDigit()">⌫</button>
  </div>
</div>

<div id="step1" class="screen">
  <div class="script-title" id="welcomeTitle"></div>
  <div style="font-size:105px;margin:10px 0;">{th['center_emoji']}🎂✨</div>
  <p class="sub-text" style="font-weight:600;margin-top:8px;">Are you excited for what's next?</p>
  <button class="cta-btn" onclick="goStep(2)">Yes ✨</button>
</div>

<div id="step2" class="screen">
  <div class="script-title">Pop all 4 balloons</div>
  <div class="balloon-grid">
    <div class="balloon-slot" onclick="popBalloon(this)">
      <div class="balloon" style="background:linear-gradient(135deg,#93c5fd,#3b82f6);"></div>
      <span class="balloon-word">{w0}</span>
    </div>
    <div class="balloon-slot" onclick="popBalloon(this)">
      <div class="balloon" style="background:linear-gradient(135deg,#f9a8d4,#ec4899);"></div>
      <span class="balloon-word">{w1}</span>
    </div>
    <div class="balloon-slot" onclick="popBalloon(this)">
      <div class="balloon" style="background:linear-gradient(135deg,#6ee7b7,#10b981);"></div>
      <span class="balloon-word">{w2}</span>
    </div>
    <div class="balloon-slot" onclick="popBalloon(this)">
      <div class="balloon" style="background:linear-gradient(135deg,#fde68a,#f59e0b);"></div>
      <span class="balloon-word">{w3}</span>
    </div>
  </div>
  <button class="cta-btn" id="balloonNext" style="display:none;" onclick="goStep(3)">Continue →</button>
</div>

<div id="step3" class="screen">
  <div class="script-title" id="candleTitle"></div>
  <div class="cake-wrap" onclick="blowOutCandle()">
    <div class="candle"><div class="flame" id="candleFlame"></div></div>
    <div class="cake-body"></div>
  </div>
  <p class="sub-text" id="wishText" style="font-style:italic;font-weight:600;min-height:24px;"></p>
  <button class="cta-btn" id="micBtn" onclick="startMicBlow()">💨 Blow into the mic</button>
  <button class="cta-btn" id="candleNext" style="display:none;" onclick="goStep(4)">Continue →</button>
</div>

<div id="step4" class="screen">
  <div class="script-title">Special Wishes For You</div>
  <div class="bouquet-stage">
    <div class="love-tag" style="top:14px;left:4px;">{t0}</div>
    <div class="love-tag" style="top:14px;right:4px;">{t1}</div>
    <div class="love-tag" style="top:135px;left:0px;">{t2}</div>
    <div class="love-tag" style="top:135px;right:0px;" id="bouquetOccTag"></div>
    <div class="bouquet-center">{th['center_emoji']}</div>
    <div class="love-tag" style="bottom:16px;left:8px;">{t3}</div>
    <div class="love-tag" style="bottom:16px;right:8px;">{t4}</div>
  </div>
  <button class="cta-btn" onclick="goStep(5)">Continue →</button>
</div>

<div id="step5" class="screen">
  <div class="script-title">Captured Memories</div>
  <p class="sub-text" style="margin-bottom:6px;">(Swipe left or right)</p>
  <div class="polaroid" id="polaroidCard">
    <img id="slideImg" alt="Memory" />
    <div class="polaroid-cap" id="slideCap"></div>
  </div>
  <div class="nav-row">
    <button class="pill-btn" onclick="movePhoto(-1)">◀ Prev</button>
    <span class="pill-btn" id="photoIdxLabel">1 / 1</span>
    <button class="pill-btn" onclick="movePhoto(1)">Next ▶</button>
  </div>
  <button class="cta-btn" onclick="goStep(6)">Open Secret Message →</button>
</div>

<div id="step6" class="screen">
  <div class="script-title">A Private Message</div>
  <div class="env-card" id="envTrigger" onclick="openLetter()">
    <div style="font-size:64px;">💌</div>
    <p style="font-weight:600;margin-top:8px;">Tap to Open Envelope</p>
  </div>
  <div class="letter-sheet" id="letterSheet">
    <div id="typedMessage" style="white-space:pre-line;"></div>
  </div>
  <button class="cta-btn" id="letterNext" style="display:none;" onclick="goStep(7)">One last surprise →</button>
</div>

<div id="step7" class="screen">
  <div id="giftPromptBox">
    <div class="script-title">One Last Thing...</div>
    <p class="sub-text">Tap the gift 3 times</p>
    <div class="gift-box" onclick="tapGift()">🎁</div>
    <div><span class="tap-badge" id="giftTapNum">0</span></div>
  </div>
  <div class="final-card" id="finalCard">
    <div style="font-size:90px;margin-bottom:8px;">🎉✨🎁</div>
    <div class="script-title" style="font-size:1.7rem;">Celebrating You!</div>
    <p class="sub-text" id="finalWishLine" style="font-style:italic;color:#374151;"></p>
    <a id="songLinkBtn" class="cta-btn" target="_blank" rel="noopener" style="display:none;text-decoration:none;margin-right:8px;">🎵 Open Song Link</a>
    <button class="cta-btn" onclick="replayAll()">↻ Replay</button>
  </div>
</div>

<script>
const DATA = {cfg};
let PAYLOAD = {{ message: '', photos: [], song: '', audio_file: '', audio_mime: 'audio/mpeg' }};
let DECRYPTED_PHOTOS = [];
let DECRYPTED_AUDIO_URL = '';
let curStep = 1, poppedCount = 0, photoIdx = 0, giftTaps = 0, enteredPin = '';

document.getElementById('welcomeTitle').textContent = DATA.occasion + ', ' + DATA.names;
document.getElementById('candleTitle').textContent = 'Make a wish, ' + DATA.names;
document.getElementById('bouquetOccTag').textContent = DATA.occasion + ' ' + DATA.names;
document.getElementById('slideCap').textContent = DATA.occasion;
document.getElementById('finalWishLine').textContent = 'Once again, ' + DATA.occasion + ' ' + DATA.names + '!';

const pinBoxesEl = document.getElementById('pinBoxes');
const pinLen = DATA.pin_len || 4;
for (let i = 0; i < pinLen; i++) {{
  const b = document.createElement('div');
  b.className = 'pin-box';
  b.id = 'pbox_' + i;
  pinBoxesEl.appendChild(b);
}}

function updatePinUI() {{
  for (let i = 0; i < pinLen; i++) document.getElementById('pbox_' + i).textContent = enteredPin[i] ? '•' : '';
}}
function pressDigit(d) {{
  if (enteredPin.length >= pinLen) return;
  enteredPin += d; updatePinUI();
  if (enteredPin.length === pinLen) verifyPin();
}}
function delDigit() {{ enteredPin = enteredPin.slice(0, -1); updatePinUI(); }}
function clearPin() {{ enteredPin = ''; updatePinUI(); document.getElementById('pinErr').textContent = ''; }}

function b64ToBuf(b64) {{
  const bin = atob(b64), arr = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) arr[i] = bin.charCodeAt(i);
  return arr;
}}

async function decryptEncAsset(encFile, mimeType, aesKey) {{
  const resp = await fetch(encFile + '?v=' + (DATA.v || '1'));
  if (!resp.ok) throw new Error('Asset fetch error');
  const buf = new Uint8Array(await resp.arrayBuffer());
  const iv = buf.slice(0, 12);
  const ct = buf.slice(12);
  const plainBuf = await window.crypto.subtle.decrypt({{ name: 'AES-GCM', iv }}, aesKey, ct);
  return URL.createObjectURL(new Blob([plainBuf], {{ type: mimeType }}));
}}

async function verifyPin() {{
  const errEl = document.getElementById('pinErr');
  const subEl = document.getElementById('lockSub');
  try {{
    const baseKey = await window.crypto.subtle.importKey('raw', new TextEncoder().encode(enteredPin), 'PBKDF2', false, ['deriveKey']);
    const aesKey = await window.crypto.subtle.deriveKey(
      {{ name: 'PBKDF2', salt: b64ToBuf(DATA.salt), iterations: 100000, hash: 'SHA-256' }},
      baseKey, {{ name: 'AES-GCM', length: 256 }}, false, ['decrypt']
    );
    const plainBuf = await window.crypto.subtle.decrypt({{ name: 'AES-GCM', iv: b64ToBuf(DATA.iv) }}, aesKey, b64ToBuf(DATA.ct));
    PAYLOAD = JSON.parse(new TextDecoder().decode(plainBuf));

    subEl.textContent = '🔓 Decrypting private photos & audio...';
    const rawPhotos = PAYLOAD.photos || [];
    DECRYPTED_PHOTOS = await Promise.all(
      rawPhotos.map(f => DATA.media_encrypted ? decryptEncAsset(f, 'image/jpeg', aesKey) : Promise.resolve(f + '?v=' + (DATA.v || '1')))
    );
    if (PAYLOAD.audio_file) {{
      DECRYPTED_AUDIO_URL = DATA.media_encrypted
        ? await decryptEncAsset(PAYLOAD.audio_file, PAYLOAD.audio_mime || 'audio/mpeg', aesKey)
        : (PAYLOAD.audio_file + '?v=' + (DATA.v || '1'));
    }}

    document.getElementById('lockScreen').style.display = 'none';
    initUnlocked();
  }} catch (e) {{
    subEl.textContent = 'End-to-End AES-256 Encrypted Keepsake';
    errEl.textContent = 'Wrong Passcode — Try Again';
    setTimeout(clearPin, 650);
  }}
}}

function initUnlocked() {{
  if (DECRYPTED_AUDIO_URL) {{
    const ca = document.getElementById('customAudio');
    ca.src = DECRYPTED_AUDIO_URL;
  }}
  if (PAYLOAD.song && PAYLOAD.song.startsWith('http')) {{
    const sb = document.getElementById('songLinkBtn');
    sb.href = PAYLOAD.song;
    sb.style.display = 'inline-block';
  }}
  goStep(1);
  startMelody();
}}

if (DATA.expires_ts && (Date.now() / 1000) > DATA.expires_ts) document.getElementById('expiredScreen').classList.add('active');
else if (DATA.encrypted) document.getElementById('lockScreen').style.display = 'flex';
else {{
  PAYLOAD = DATA.payload || PAYLOAD;
  DECRYPTED_PHOTOS = (PAYLOAD.photos || []).map(f => f + '?v=' + (DATA.v || '1'));
  if (PAYLOAD.audio_file) DECRYPTED_AUDIO_URL = PAYLOAD.audio_file + '?v=' + (DATA.v || '1');
  initUnlocked();
}}

function goStep(n) {{
  if (n === 5 && !DECRYPTED_PHOTOS.length) n = 6;
  curStep = n;
  document.querySelectorAll('.screen').forEach(s => s.classList.remove('active'));
  document.getElementById('step' + n).classList.add('active');
  document.getElementById('backBtn').style.visibility = n > 1 ? 'visible' : 'hidden';
  const sc = document.getElementById('stepCounter');
  if (n === 2) {{ sc.style.display = 'inline-block'; sc.textContent = poppedCount + '/4 Popped'; }}
  else sc.style.display = 'none';
  if (n === 5) renderPhoto();
  window.scrollTo(0, 0);
}}

function prevStep() {{
  if (curStep <= 1) return;
  let prev = curStep - 1;
  if (prev === 5 && !DECRYPTED_PHOTOS.length) prev = 4;
  goStep(prev);
}}

function popBalloon(el) {{
  if (el.classList.contains('popped')) return;
  el.classList.add('popped');
  poppedCount++;
  document.getElementById('stepCounter').textContent = poppedCount + '/4 Popped';
  burstConfetti(28);
  if (poppedCount >= 4) document.getElementById('balloonNext').style.display = 'inline-block';
}}

let candleOut = false;
function blowOutCandle() {{
  if (candleOut) return;
  candleOut = true;
  document.getElementById('candleFlame').style.display = 'none';
  document.getElementById('wishText').textContent = '✨ Close your eyes & make a wish ✨';
  document.getElementById('micBtn').style.display = 'none';
  document.getElementById('candleNext').style.display = 'inline-block';
  burstConfetti(40);
}}

async function startMicBlow() {{
  try {{
    const stream = await navigator.mediaDevices.getUserMedia({{ audio: true }});
    const ctx = new (window.AudioContext || window.webkitAudioContext)();
    const src = ctx.createMediaStreamSource(stream);
    const analyser = ctx.createAnalyser();
    analyser.fftSize = 256;
    src.connect(analyser);
    const data = new Uint8Array(analyser.frequencyBinCount);
    document.getElementById('micBtn').textContent = '🌬️ Blow now...';
    const chk = setInterval(() => {{
      if (candleOut) {{ clearInterval(chk); stream.getTracks().forEach(t => t.stop()); return; }}
      analyser.getByteFrequencyData(data);
      const avg = data.reduce((a, b) => a + b, 0) / data.length;
      if (avg > 42) {{ clearInterval(chk); stream.getTracks().forEach(t => t.stop()); blowOutCandle(); }}
    }}, 120);
  }} catch (e) {{ blowOutCandle(); }}
}}

function renderPhoto() {{
  if (!DECRYPTED_PHOTOS.length) return;
  photoIdx = (photoIdx + DECRYPTED_PHOTOS.length) % DECRYPTED_PHOTOS.length;
  document.getElementById('slideImg').src = DECRYPTED_PHOTOS[photoIdx];
  document.getElementById('photoIdxLabel').textContent = (photoIdx + 1) + ' / ' + DECRYPTED_PHOTOS.length;
}}
function movePhoto(dir) {{ photoIdx += dir; renderPhoto(); }}

let touchX = 0;
const pCard = document.getElementById('polaroidCard');
pCard.addEventListener('touchstart', e => {{ touchX = e.changedTouches[0].screenX; }});
pCard.addEventListener('touchend', e => {{
  const dx = e.changedTouches[0].screenX - touchX;
  if (Math.abs(dx) > 35) movePhoto(dx < 0 ? 1 : -1);
}});

let letterOpened = false;
function openLetter() {{
  if (letterOpened) return;
  letterOpened = true;
  document.getElementById('envTrigger').style.display = 'none';
  document.getElementById('letterSheet').classList.add('open');
  const fullText = 'Dear ' + DATA.names + ',\\n\\n' + (PAYLOAD.message || '') + '\\n\\nWith warm wishes ✨';
  const target = document.getElementById('typedMessage');
  let i = 0;
  const iv = setInterval(() => {{
    target.textContent += fullText.charAt(i);
    i++;
    if (i >= fullText.length) {{ clearInterval(iv); document.getElementById('letterNext').style.display = 'inline-block'; }}
  }}, 26);
}}

function tapGift() {{
  giftTaps++;
  document.getElementById('giftTapNum').textContent = giftTaps;
  if (giftTaps >= 3) {{
    document.getElementById('giftPromptBox').style.display = 'none';
    document.getElementById('finalCard').style.display = 'block';
    burstConfetti(80);
  }}
}}

function replayAll() {{
  poppedCount = 0; candleOut = false; photoIdx = 0; giftTaps = 0; letterOpened = false;
  document.querySelectorAll('.balloon-slot').forEach(b => b.classList.remove('popped'));
  document.getElementById('balloonNext').style.display = 'none';
  document.getElementById('candleFlame').style.display = 'block';
  document.getElementById('wishText').textContent = '';
  document.getElementById('micBtn').style.display = 'inline-block';
  document.getElementById('micBtn').textContent = '💨 Blow into the mic';
  document.getElementById('candleNext').style.display = 'none';
  document.getElementById('envTrigger').style.display = 'flex';
  document.getElementById('letterSheet').classList.remove('open');
  document.getElementById('typedMessage').textContent = '';
  document.getElementById('letterNext').style.display = 'none';
  document.getElementById('giftPromptBox').style.display = 'block';
  document.getElementById('giftTapNum').textContent = '0';
  document.getElementById('finalCard').style.display = 'none';
  goStep(1);
}}

let audioCtx = null, melTimer = null, musicOn = false, stepN = 0;
const NOTES = [523.25, 659.25, 783.99, 659.25, 587.33, 698.46, 880.00, 698.46, 523.25, 659.25, 783.99, 1046.50];
function playTone(f) {{
  if (!audioCtx) return;
  const o = audioCtx.createOscillator(), g = audioCtx.createGain();
  o.type = 'sine'; o.frequency.value = f;
  g.gain.setValueAtTime(0.05, audioCtx.currentTime);
  g.gain.exponentialRampToValueAtTime(0.0001, audioCtx.currentTime + 1.1);
  o.connect(g); g.connect(audioCtx.destination); o.start(); o.stop(audioCtx.currentTime + 1.15);
}}
function startMelody() {{
  if (musicOn) return;
  const ca = document.getElementById('customAudio');
  if (DECRYPTED_AUDIO_URL && ca.src) {{
    ca.play().then(() => {{
      musicOn = true;
      document.getElementById('musicBtn').textContent = '🔊 Mute';
    }}).catch(() => {{}});
    return;
  }}
  try {{
    audioCtx = audioCtx || new (window.AudioContext || window.webkitAudioContext)();
    if (audioCtx.state === 'suspended') audioCtx.resume();
    musicOn = true; document.getElementById('musicBtn').textContent = '🔊 Mute';
    playTone(NOTES[stepN++ % NOTES.length]);
    melTimer = setInterval(() => {{ if (musicOn) playTone(NOTES[stepN++ % NOTES.length]); }}, 520);
  }} catch (e) {{}}
}}
function toggleMusic() {{
  const ca = document.getElementById('customAudio');
  if (!musicOn) startMelody();
  else {{
    musicOn = false;
    if (ca && !ca.paused) ca.pause();
    if (melTimer) clearInterval(melTimer);
    document.getElementById('musicBtn').textContent = '🎵 Music';
  }}
}}

const cvs = document.getElementById('fx'), ctx = cvs.getContext('2d');
let W, H, particles = [];
function resize() {{ W = cvs.width = window.innerWidth; H = cvs.height = window.innerHeight; }}
window.addEventListener('resize', resize); resize();
function burstConfetti(count) {{
  const cols = ['#ec4899', '#f43f5e', '#fbbf24', '#38bdf8', '#a855f7', '#10b981'];
  for (let i = 0; i < count; i++) {{
    particles.push({{ x: W * 0.5, y: H * 0.42, vx: (Math.random() - 0.5) * 9, vy: (Math.random() - 0.7) * 9, sz: Math.random() * 6 + 4, col: cols[i % cols.length], life: 1, type: 'conf' }});
  }}
}}
setInterval(() => {{
  particles.push({{ x: Math.random() * W, y: H + 10, vx: (Math.random() - 0.5) * 0.8, vy: -(Math.random() * 1.4 + 0.7), sz: Math.random() * 10 + 10, col: 'rgba(251,191,36,0.22)', life: 1, type: 'spark' }});
}}, 650);
function anim() {{
  ctx.clearRect(0, 0, W, H);
  for (let i = particles.length - 1; i >= 0; i--) {{
    const p = particles[i];
    p.x += p.vx; p.y += p.vy;
    if (p.type === 'conf') {{ p.vy += 0.18; p.life -= 0.016; ctx.fillStyle = p.col; ctx.globalAlpha = Math.max(0, p.life); ctx.fillRect(p.x, p.y, p.sz, p.sz * 0.6); }}
    else {{ ctx.fillStyle = p.col; ctx.globalAlpha = 1; ctx.font = p.sz + 'px serif'; ctx.fillText('✦', p.x, p.y); if (p.y < -20) p.life = 0; }}
    if (p.life <= 0) particles.splice(i, 1);
  }}
  ctx.globalAlpha = 1;
  requestAnimationFrame(anim);
}}
anim();
</script>
</body>
</html>"""


def make_badge_qr(live_url, fill_hex, badge_char, size_px=520):
    qr = qrcode.QRCode(version=2, error_correction=qrcode.constants.ERROR_CORRECT_H, box_size=14, border=2)
    qr.add_data(live_url)
    qr.make(fit=True)
    qr_img = qr.make_image(fill_color=fill_hex, back_color="#ffffff").convert("RGBA").resize((size_px, size_px))

    draw = ImageDraw.Draw(qr_img)
    cx, cy = size_px // 2, size_px // 2
    r = int(size_px * 0.11)
    draw.ellipse([cx - r - 6, cy - r - 6, cx + r + 6, cy + r + 6], fill="#ffffff", outline=fill_hex, width=5)
    try:
        f_em = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", int(r * 1.15))
    except Exception:
        f_em = ImageFont.load_default()
    bbox = draw.textbbox((0, 0), badge_char, font=f_em)
    ew, eh = bbox[2] - bbox[0], bbox[3] - bbox[1]
    draw.text((cx - ew // 2, cy - eh // 2 - 4), badge_char, font=f_em, fill=fill_hex)
    return qr_img


def make_luxury_qr_card_and_sticker(live_url, names, occasion, has_pin, theme_key, out_card_png, out_sticker_png):
    th = THEMES[theme_key]
    qr_rgba = make_badge_qr(live_url, th["card_bg"], th["badge_char"], 520)

    sticker = Image.new("RGBA", (620, 620), (0, 0, 0, 0))
    s_draw = ImageDraw.Draw(sticker)
    s_draw.rounded_rectangle([14, 14, 606, 606], radius=42, fill="#ffffff", outline=th["card_border"], width=10)
    sticker.paste(qr_rgba, (50, 50), qr_rgba)
    sticker.save(out_sticker_png)

    W, H = 900, 1350
    card = Image.new("RGB", (W, H), th["card_bg"])
    draw = ImageDraw.Draw(card)
    draw.rectangle([28, 28, W - 28, H - 28], outline=th["card_border"], width=5)
    draw.rectangle([44, 44, W - 44, H - 44], outline="#ffffff", width=2)
    try:
        f_title = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 44)
        f_sub = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 34)
        f_sm = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 26)
    except Exception:
        f_title = f_sub = f_sm = ImageFont.load_default()

    def draw_centered(y, text, font, fill):
        bbox = draw.textbbox((0, 0), text, font=font)
        tw = bbox[2] - bbox[0]
        draw.text(((W - tw) // 2, y), text, font=font, fill=fill)

    draw_centered(110, "A SECRET INTERACTIVE GIFT", f_sm, th["card_border"])
    draw_centered(175, occasion.upper()[:30], f_title, "#ffffff")
    draw_centered(250, f"For: {names[:32]}", f_sub, th["card_border"])

    qx, qy = (W - 520) // 2, 360
    draw.rectangle([qx - 22, qy - 22, qx + 542, qy + 542], fill="#ffffff", outline=th["card_border"], width=8)
    card.paste(qr_rgba.convert("RGB"), (qx, qy))

    draw_centered(960, "Scan with Phone Camera to Open", f_sub, "#ffffff")
    if has_pin:
        draw_centered(1030, "Protected with Private Passcode", f_sub, th["card_border"])
    else:
        draw_centered(1030, "Interactive Surprise & Memories Inside", f_sm, "#e2e8f0")

    draw_centered(1220, "BABA JI DESIGNER • Private Keepsake Edition", f_sm, "#94a3b8")
    card.save(out_card_png)


def discord_headers(token):
    return {"Authorization": f"Bot {token}"}


def react_done(token, channel_id, msg_id):
    try:
        requests.put(
            f"https://discord.com/api/v10/channels/{channel_id}/messages/{msg_id}/reactions/%E2%9C%85/@me",
            headers=discord_headers(token),
            timeout=15,
        )
    except Exception:
        pass


def send_reply_to_discord(token, channel_id, reply_to_id, caption, png_paths=None):
    url = f"https://discord.com/api/v10/channels/{channel_id}/messages"
    payload = {"content": caption, "message_reference": {"message_id": reply_to_id}}
    valid = [p for p in (png_paths or []) if p and os.path.exists(p)]
    if valid:
        opened = []
        try:
            files_dict = {}
            for idx, p in enumerate(valid):
                fh = open(p, "rb")
                opened.append(fh)
                files_dict[f"files[{idx}]"] = (os.path.basename(p), fh, "image/png")
            requests.post(
                url,
                headers=discord_headers(token),
                data={"payload_json": json.dumps(payload)},
                files=files_dict,
                timeout=45,
            )
        finally:
            for fh in opened:
                fh.close()
    else:
        requests.post(url, headers=discord_headers(token), json=payload, timeout=20)


def main():
    token = os.getenv("DISCORD_BOT_TOKEN", "").strip()
    channel_id = os.getenv("QR_ORDERS_CHANNEL_ID", "").strip()
    if not token or not channel_id:
        raise RuntimeError("DISCORD_BOT_TOKEN ya QR_ORDERS_CHANNEL_ID secret missing hai.")

    now_ts = int(time.time())
    cleanup_expired_gifts(now_ts)

    gh_repo = (os.getenv("GITHUB_REPOSITORY") or "").strip()
    owner, repo = gh_repo.split("/", 1) if "/" in gh_repo else ("tiktokAgent", "auto_empires")
    ensure_portfolio_index()

    r = requests.get(
        f"https://discord.com/api/v10/channels/{channel_id}/messages?limit=20",
        headers=discord_headers(token),
        timeout=25,
    )
    if r.status_code != 200:
        raise RuntimeError(f"Discord read error {r.status_code}: {r.text[:200]}")

    messages = list(reversed(r.json()))
    processed = load_processed()
    made_count = 0

    for msg in messages:
        mid = str(msg.get("id") or "")
        if not mid or mid in processed:
            continue
        if msg.get("author", {}).get("bot"):
            processed.append(mid)
            continue

        content = (msg.get("content") or "").strip()
        attachments = msg.get("attachments") or []
        if not content and not attachments:
            processed.append(mid)
            continue

        names, occasion, pin_code, song_url, message, theme_key, expiry_days = parse_order_text(content)
        if not names:
            names = "Someone Special"

        expires_ts = now_ts + expiry_days * 86400
        slug = slugify(names)
        gift_dir = os.path.join("gifts", slug)
        os.makedirs(gift_dir, exist_ok=True)

        salt, aesgcm = derive_aesgcm(pin_code) if pin_code else (None, None)
        photo_files, audio_file, audio_mime = download_and_secure_attachments(attachments, gift_dir, aesgcm)

        if not photo_files and "no photo" not in content.lower():
            shutil.rmtree(gift_dir, ignore_errors=True)
            send_reply_to_discord(
                token, channel_id, mid,
                "⚠️ **Koi photo attach nahi hui!** Tasveerein (aur optional MP3 song/voice note) ek hi message mein bhej dein."
            )
            processed.append(mid)
            continue

        html_code = build_gift_html(
            names, occasion, message, pin_code, song_url, audio_file, audio_mime,
            photo_files, theme_key, expiry_days, expires_ts, now_ts, salt, aesgcm
        )
        with open(os.path.join(gift_dir, "index.html"), "w", encoding="utf-8") as f:
            f.write(html_code)
        with open(os.path.join(gift_dir, "meta.json"), "w", encoding="utf-8") as f:
            json.dump({"names": names, "occasion": occasion, "created_ts": now_ts, "expires_ts": expires_ts}, f)

        live_url = f"https://{owner.lower()}.github.io/{repo}/gifts/{slug}/"
        card_png = f"QR_Card_{slug}.png"
        sticker_png = f"QR_Sticker_{slug}.png"
        make_luxury_qr_card_and_sticker(live_url, names, occasion, bool(pin_code), theme_key, card_png, sticker_png)

        sec_note = f"Full AES-256 Encrypted Media & Text (PIN: `{pin_code}` — card par hidden hai)" if pin_code else "Open Link (No Passcode)"
        audio_note = "Encrypted Custom Audio" if audio_file else "Built-in Piano Melody"
        caption = (
            f"🎁 **ENCRYPTED QR GIFT PACK READY (Card + Print Sticker)!**\n"
            f"• **For:** `{names}` | **Occasion:** `{occasion}` | **Theme:** `{theme_key.upper()}`\n"
            f"• **Media:** `{len(photo_files)}` Encrypted Photos + `{audio_note}` | **Validity:** `{expiry_days} Days`\n"
            f"• **Privacy:** `{sec_note}`\n"
            f"• **Live Link:** {live_url}"
        )
        send_reply_to_discord(token, channel_id, mid, caption, [card_png, sticker_png])
        react_done(token, channel_id, mid)

        processed.append(mid)
        made_count += 1
        time.sleep(1.0)

    save_processed(processed)
    print(f"Done. New QR gifts created: {made_count}")


if __name__ == "__main__":
    main()
