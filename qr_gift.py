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
CUSTOM_BASE_URL = "https://babajidesigner.pages.dev"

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
                if meta.get("is_demo"):
                    continue
                if now_ts > int(meta.get("expires_ts", now_ts + 86400)):
                    shutil.rmtree(gdir, ignore_errors=True)
            except Exception:
                pass


def generate_ai_letter(names, occasion, lang_mode):
    mode = (lang_mode or "").strip().lower()
    is_urdu = "urdu" in mode
    fallback = (
        f"پیارے {names}،\n{occasion} کے اس خوبصورت موقع پر دل کی گہرائیوں سے ڈھیروں دعائیں اور مبارکباد! "
        "اللہ تعالیٰ آپ کی زندگی کو ہمیشہ خوشیوں، صحت اور کامیابیوں سے روشن رکھے۔ آمین ✨"
        if is_urdu else
        f"On this wonderful occasion of {occasion}, wishing you endless happiness, blessings, and unforgettable memories. "
        "May every step ahead bring new joy and success to your life!"
    )
    api_key = os.getenv("GROQ_API_KEY", "").strip()
    if not api_key:
        return fallback

    lang_prompt = (
        "Write a deeply touching, poetic 3-4 line keepsake message in graceful Urdu script (اردو) with warm blessings."
        if is_urdu else
        "Write a heartfelt, warm, memorable 3-4 line keepsake message in elegant English."
    )
    try:
        r = requests.post(
            "https://api.groq.com/openai/v1/chat/completions",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json={
                "model": "llama-3.3-70b-versatile",
                "temperature": 0.8,
                "messages": [
                    {"role": "system", "content": "Output ONLY the final letter body text. No titles, no quotes, no markdown."},
                    {"role": "user", "content": f"Recipient: {names}\nOccasion: {occasion}\nTask: {lang_prompt}"},
                ],
            },
            timeout=25,
        )
        if r.status_code == 200:
            txt = (r.json()["choices"][0]["message"]["content"] or "").strip()
            if txt:
                return txt
    except Exception as e:
        print("AI letter fallback used:", e)
    return fallback


def make_demo_slide(path, bg_hex, border_hex, title, subtitle):
    img = Image.new("RGB", (720, 960), bg_hex)
    draw = ImageDraw.Draw(img)
    draw.rectangle([32, 32, 688, 928], outline=border_hex, width=6)
    draw.rectangle([50, 50, 670, 910], outline="#ffffff", width=2)
    try:
        f1 = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 44)
        f2 = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 28)
    except Exception:
        f1 = f2 = ImageFont.load_default()

    def center_txt(y, t, f, col):
        bb = draw.textbbox((0, 0), t, font=f)
        draw.text(((720 - (bb[2] - bb[0])) // 2, y), t, font=f, fill=col)

    center_txt(360, title, f1, "#ffffff")
    center_txt(440, subtitle, f2, border_hex)
    center_txt(780, "BABA JI DESIGNER • LIVE PREVIEW", f2, "#cbd5e1")
    img.save(path, format="JPEG", quality=88)


def ensure_demos_and_portfolio(now_ts):
    demos = [
        ("demo-rose", "Sara & Zain", "Happy Birthday", "rose",
         "Wishing you a day filled with love, laughter, and magical moments!",
         ["Sweetest Memory", "Best Day Ever"]),
        ("demo-gold", "Hamza & Ayesha", "Nikah Mubarak", "gold",
         "May Allah bless this beautiful union with endless love, peace, and Barakah. Ameen!",
         ["Blessed Beginning", "Forever Together"]),
        ("demo-party", "Team Alpha", "1 Million Milestone", "party",
         "Huge congratulations on smashing this incredible milestone! Onward and upward!",
         ["Unstoppable Journey", "Victory Celebration"]),
    ]
    for slug, names, occ, tkey, msg, caps in demos:
        gdir = os.path.join("gifts", slug)
        os.makedirs(gdir, exist_ok=True)
        th = THEMES[tkey]
        p1, p2 = os.path.join(gdir, "demo1.jpg"), os.path.join(gdir, "demo2.jpg")
        if not os.path.exists(p1):
            make_demo_slide(p1, th["card_bg"], th["card_border"], occ, names)
        if not os.path.exists(p2):
            make_demo_slide(p2, th["card_bg"], th["card_border"], "CHERISHED MEMORIES", "Cinematic Keepsake Reel")
        html_code = build_gift_html(
            names, occ, msg, "", "", "", "audio/mpeg", "", "video/mp4",
            ["demo1.jpg", "demo2.jpg"], caps, tkey, 3650, now_ts + 3650 * 86400, now_ts
        )
        with open(os.path.join(gdir, "index.html"), "w", encoding="utf-8") as f:
            f.write(html_code)
        with open(os.path.join(gdir, "meta.json"), "w", encoding="utf-8") as f:
            json.dump({"names": names, "occasion": occ, "created_ts": now_ts, "expires_ts": now_ts + 3650 * 86400, "is_demo": True}, f)

    wa_num = re.sub(r"[^0-9]", "", os.getenv("WHATSAPP_NUMBER", ""))
    wa_link = f"https://wa.me/{wa_num}?text=Hi!%20I%20want%20to%20order%20a%20Custom%20QR%20Gift%20Card" if wa_num else "#demos"
    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>BABA JI DESIGNER — Custom Interactive QR Keepsakes</title>
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{ font-family: 'Segoe UI', system-ui, sans-serif; background: #090d16; color: #f8fafc; text-align: center; padding: 36px 18px 70px; }}
  .wrap {{ max-width: 620px; margin: 0 auto; }}
  .pill {{ display: inline-block; padding: 6px 16px; border-radius: 999px; background: rgba(251,191,36,0.14); border: 1px solid rgba(251,191,36,0.45); color: #fbbf24; font-size: 12px; letter-spacing: 1.5px; text-transform: uppercase; margin-bottom: 14px; }}
  h1 {{ font-size: 2.15rem; line-height: 1.2; background: linear-gradient(135deg, #fde68a, #f59e0b); -webkit-background-clip: text; -webkit-text-fill-color: transparent; margin-bottom: 12px; }}
  p.lead {{ color: #94a3b8; line-height: 1.6; margin-bottom: 24px; font-size: 1rem; }}
  .demo-row {{ display: grid; grid-template-columns: repeat(3, 1fr); gap: 10px; margin-bottom: 28px; }}
  @media (max-width: 520px) {{ .demo-row {{ grid-template-columns: 1fr; }} }}
  .demo-btn {{
    display: block; text-decoration: none; padding: 14px 12px; border-radius: 16px;
    font-weight: 700; font-size: 0.9rem; border: 1px solid rgba(255,255,255,0.16); color: #fff;
    transition: transform 0.2s;
  }}
  .demo-btn:hover {{ transform: translateY(-2px); }}
  .d-rose {{ background: linear-gradient(135deg, #831843, #be185d); }}
  .d-gold {{ background: linear-gradient(135deg, #451a03, #b45309); }}
  .d-party {{ background: linear-gradient(135deg, #1e3a8a, #0284c7); }}
  .grid {{ display: grid; grid-template-columns: 1fr 1fr; gap: 12px; text-align: left; margin-bottom: 28px; }}
  .card {{ background: #111827; border: 1px solid #1f2937; border-radius: 16px; padding: 16px; }}
  .card h3 {{ color: #fde68a; font-size: 0.95rem; margin-bottom: 6px; }}
  .card p {{ color: #9ca3af; font-size: 0.83rem; line-height: 1.45; }}
  .cta {{ display: inline-block; background: linear-gradient(135deg, #fbbf24, #d97706); color: #090d16; font-weight: 700; padding: 14px 32px; border-radius: 999px; text-decoration: none; font-size: 1rem; box-shadow: 0 10px 25px rgba(245,158,11,0.35); }}
</style>
</head>
<body>
<div class="wrap">
  <div class="pill">BABA JI DESIGNER • DIGITAL KEEPSAKE STUDIO</div>
  <h1>Turn Memories Into a Secret Scannable QR Gift</h1>
  <p class="lead">Full AES-256 encrypted cinematic QR experiences for Birthdays, Weddings, Eid, Anniversaries &amp; Milestones—complete with Front/Back Print Cards &amp; Stickers.</p>

  <div id="demos" style="margin-bottom:10px;font-size:0.85rem;color:#fbbf24;font-weight:600;letter-spacing:1px;">TAP TO TRY LIVE INTERACTIVE DEMOS</div>
  <div class="demo-row">
    <a class="demo-btn d-rose" href="./gifts/demo-rose/">🎂 Rose Birthday Demo</a>
    <a class="demo-btn d-gold" href="./gifts/demo-gold/">👑 Royal Gold Nikah Demo</a>
    <a class="demo-btn d-party" href="./gifts/demo-party/">🏆 Party Milestone Demo</a>
  </div>

  <div class="grid">
    <div class="card"><h3>🔒 Full Media Encryption</h3><p>Photos, video clips, custom songs &amp; letters are AES-256 encrypted—nothing opens without your secret PIN.</p></div>
    <div class="card"><h3>🎬 Cinematic Video-Style Reel</h3><p>Photos auto-animate with smooth Ken Burns zoom, pan transitions &amp; story progress bars.</p></div>
    <div class="card"><h3>🎵 Custom Song &amp; Romantic Piano</h3><p>Attach any MP3 song or enjoy warm built-in romantic piano chords synced with your memories.</p></div>
    <div class="card"><h3>🖨️ Print-Ready Card &amp; Sticker</h3><p>Includes Front QR Card, Back PIN Card, and transparent sticker for mugs &amp; gift boxes.</p></div>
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
    occasion = ""
    pin_code = ""
    song_url = ""
    message = ""
    theme_raw = ""
    ai_letter_lang = ""
    captions = []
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
        m_ai = re.match(r"^(?:ai(?:\s*letter)?)\s*[:=\-]\s*(.+)$", ln, flags=re.IGNORECASE)
        m_cap = re.match(r"^(?:captions?|caps?)\s*[:=\-]\s*(.+)$", ln, flags=re.IGNORECASE)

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
            expiry_days = max(1, min(3650, int(m_days.group(1))))
        elif m_ai:
            ai_letter_lang = m_ai.group(1).strip()
        elif m_cap:
            captions = [c.strip() for c in m_cap.group(1).split("|") if c.strip()]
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
        names = unmatched.pop(0)[:40]

    if not occasion and len(unmatched) == 1 and len(unmatched[0].split()) <= 3 and len(unmatched[0]) <= 32:
        occasion = unmatched.pop(0)

    if not occasion:
        occasion = "Happy Birthday"

    if unmatched and not message:
        message = "\n".join(unmatched)

    if not message:
        if ai_letter_lang:
            message = generate_ai_letter(names or "Someone Special", occasion, ai_letter_lang)
        else:
            message = (
                "You are truly special, deeply appreciated, and unforgettable. "
                "Every moment shared with you is a treasure. Wishing you endless joy, "
                "blessings, and success today and always!"
            )

    theme_key = detect_theme(theme_raw, occasion)
    return names.strip(), occasion.strip(), pin_code.strip(), song_url.strip(), message.strip(), theme_key, expiry_days, captions


def derive_aesgcm(pin_code):
    salt = os.urandom(16)
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=100000)
    key = kdf.derive(pin_code.encode("utf-8"))
    return salt, AESGCM(key)


def encrypt_blob(raw_bytes, aesgcm):
    iv = os.urandom(12)
    return iv + aesgcm.encrypt(iv, raw_bytes, None)


def fetch_discord_bytes(att, timeout=40):
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124.0 Safari/537.36"
    }
    urls = [u for u in (att.get("url"), att.get("proxy_url")) if u]
    last_err = "no url"
    for u in urls:
        for _ in range(2):
            try:
                r = requests.get(u, headers=headers, timeout=timeout)
                if r.status_code == 200 and len(r.content) > 500:
                    return r.content, ""
                last_err = f"HTTP {r.status_code}"
            except Exception as e:
                last_err = str(e)[:60]
            time.sleep(0.8)
    return None, last_err


def download_and_secure_attachments(attachments, gift_dir, aesgcm=None):
    saved_photos = []
    saved_audio = ""
    audio_mime = "audio/mpeg"
    saved_video = ""
    video_mime = "video/mp4"
    fail_notes = []

    try:
        import pillow_heif
        pillow_heif.register_heif_opener()
    except Exception:
        pass

    aud_map = {".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".wav": "audio/wav", ".ogg": "audio/ogg", ".aac": "audio/aac"}
    vid_map = {".mp4": "video/mp4", ".mov": "video/quicktime", ".webm": "video/webm"}

    for att in (attachments or [])[:MAX_PHOTOS + 3]:
        fname = (att.get("filename") or "file").lower()
        ctype = (att.get("content_type") or "").lower()
        size = int(att.get("size") or 0)
        if size > 24 * 1024 * 1024:
            fail_notes.append(f"`{fname}` > 24MB")
            continue

        ext = os.path.splitext(fname)[1]
        is_audio = ctype.startswith("audio/") or ext in aud_map
        is_video = ctype.startswith("video/") or ext in vid_map

        if is_audio and not saved_audio:
            use_ext = ext if ext in aud_map else ".mp3"
            audio_mime = aud_map[use_ext]
            raw, err = fetch_discord_bytes(att, timeout=40)
            if raw:
                if aesgcm:
                    audio_name = f"aud_{secrets.token_hex(8)}.enc"
                    with open(os.path.join(gift_dir, audio_name), "wb") as af:
                        af.write(encrypt_blob(raw, aesgcm))
                else:
                    audio_name = f"voice_song{use_ext}"
                    with open(os.path.join(gift_dir, audio_name), "wb") as af:
                        af.write(raw)
                saved_audio = audio_name
            else:
                fail_notes.append(f"`{fname}` ({err})")
            continue

        if is_video and not saved_video:
            use_ext = ext if ext in vid_map else ".mp4"
            video_mime = vid_map[use_ext]
            raw, err = fetch_discord_bytes(att, timeout=55)
            if raw:
                if aesgcm:
                    video_name = f"vid_{secrets.token_hex(8)}.enc"
                    with open(os.path.join(gift_dir, video_name), "wb") as vf:
                        vf.write(encrypt_blob(raw, aesgcm))
                else:
                    video_name = f"clip{use_ext}"
                    with open(os.path.join(gift_dir, video_name), "wb") as vf:
                        vf.write(raw)
                saved_video = video_name
            else:
                fail_notes.append(f"`{fname}` ({err})")
            continue

        if len(saved_photos) >= MAX_PHOTOS:
            continue

        raw, err = fetch_discord_bytes(att, timeout=40)
        if not raw:
            fail_notes.append(f"`{fname}` ({err})")
            continue

        try:
            img = Image.open(BytesIO(raw)).convert("RGB")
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
        except Exception as e:
            fail_notes.append(f"`{fname}` ({type(e).__name__})")

    return saved_photos, saved_audio, audio_mime, saved_video, video_mime, fail_notes


def build_gift_html(names, occasion, message, pin_code, song_url, audio_file, audio_mime, video_file, video_mime, photo_files, captions, theme_key, expiry_days, expires_ts, build_ts, salt=None, aesgcm=None):
    th = THEMES[theme_key]
    secret_obj = {
        "message": message,
        "photos": photo_files,
        "captions": captions,
        "song": song_url,
        "audio_file": audio_file,
        "audio_mime": audio_mime,
        "video_file": video_file,
        "video_mime": video_mime,
    }
    if pin_code and salt is not None and aesgcm is not None:
        raw_bytes = json.dumps(secret_obj, ensure_ascii=False).encode("utf-8")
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
    }, ensure_ascii=False).replace("</", "<\\/")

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
  @import url('https://fonts.googleapis.com/css2?family=Noto+Nastaliq+Urdu:wght@400;600&family=Playfair+Display:ital,wght@0,600;0,700;1,600&family=Poppins:wght@400;500;600;700&display=swap');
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

  /* Cinematic Video-Style Reel Frame */
  .reel-frame {{
    position: relative; width: 100%; max-width: 340px; aspect-ratio: 3 / 4;
    background: #090d16; border-radius: 22px; overflow: hidden;
    box-shadow: 0 20px 44px rgba(0,0,0,0.42); border: 2.5px solid {th['accent']};
    margin: 8px auto; touch-action: pan-y;
  }}
  .reel-bars {{
    position: absolute; top: 10px; left: 10px; right: 10px; z-index: 12;
    display: flex; gap: 5px;
  }}
  .reel-bar-bg {{
    flex: 1; height: 3.5px; border-radius: 4px; background: rgba(255,255,255,0.32); overflow: hidden;
  }}
  .reel-bar-fill {{
    width: 0%; height: 100%; background: #ffffff; border-radius: 4px;
  }}
  .reel-badge {{
    position: absolute; top: 22px; left: 12px; z-index: 12;
    background: rgba(0,0,0,0.48); backdrop-filter: blur(4px); color: #fff;
    font-size: 10px; font-weight: 700; letter-spacing: 1.2px; padding: 3px 9px; border-radius: 999px;
  }}
  .reel-frame img, .reel-frame video {{
    width: 100%; height: 100%; object-fit: cover; display: block;
  }}
  .reel-vignette {{
    position: absolute; inset: 0; pointer-events: none; z-index: 8;
    background: linear-gradient(180deg, rgba(0,0,0,0.28) 0%, transparent 25%, transparent 62%, rgba(0,0,0,0.82) 100%);
  }}
  .reel-shimmer {{
    position: absolute; inset: 0; pointer-events: none; z-index: 9;
    background: radial-gradient(circle at 25% 20%, rgba(255,255,255,0.16), transparent 55%);
    animation: lightSweep 4.2s ease-in-out infinite alternate;
  }}
  @keyframes lightSweep {{
    0% {{ opacity: 0.35; transform: scale(1) translate(0, 0); }}
    100% {{ opacity: 0.85; transform: scale(1.12) translate(12px, 16px); }}
  }}
  @keyframes kbZoomIn {{
    0% {{ transform: scale(1.0) translate(0, 0); opacity: 0.25; }}
    12% {{ opacity: 1; }}
    100% {{ transform: scale(1.16) translate(-1.5%, -1.5%); opacity: 1; }}
  }}
  @keyframes kbZoomOut {{
    0% {{ transform: scale(1.17) translate(1.5%, -1%); opacity: 0.25; }}
    12% {{ opacity: 1; }}
    100% {{ transform: scale(1.02) translate(-1%, 1%); opacity: 1; }}
  }}
  @keyframes kbPanRight {{
    0% {{ transform: scale(1.12) translate(-2.5%, 0); opacity: 0.25; }}
    12% {{ opacity: 1; }}
    100% {{ transform: scale(1.12) translate(2.5%, -1%); opacity: 1; }}
  }}
  .anim-kb-0 {{ animation: kbZoomIn 4.2s ease-out forwards; }}
  .anim-kb-1 {{ animation: kbZoomOut 4.2s ease-out forwards; }}
  .anim-kb-2 {{ animation: kbPanRight 4.2s ease-out forwards; }}

  .reel-caption-box {{
    position: absolute; bottom: 16px; left: 14px; right: 14px; z-index: 12; text-align: center;
  }}
  .reel-cap-text {{
    font-family: 'Playfair Display', serif; font-style: italic; font-size: 1.25rem;
    color: #ffffff; text-shadow: 0 2px 10px rgba(0,0,0,0.85);
    animation: capRise 0.65s ease;
  }}
  @keyframes capRise {{ from {{ opacity: 0; transform: translateY(10px); }} to {{ opacity: 1; transform: translateY(0); }} }}

  .nav-row {{ display: flex; gap: 8px; justify-content: center; align-items: center; margin-top: 12px; flex-wrap: wrap; }}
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
    line-height: 1.8; color: #1f2937; min-height: 240px;
  }}
  .letter-sheet.rtl-urdu {{
    direction: rtl; text-align: right; font-style: normal;
    font-family: 'Noto Nastaliq Urdu', 'Segoe UI', Tahoma, sans-serif;
    font-size: 1.12rem; line-height: 2.25;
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
  <button class="cta-btn" onclick="goStep(5)">Watch Memory Reel →</button>
</div>

<div id="step5" class="screen">
  <div class="script-title">Captured Memories</div>
  <div class="reel-frame" id="polaroidCard">
    <div class="reel-bars" id="reelBars"></div>
    <div class="reel-badge">🎬 MEMORY REEL</div>
    <img id="slideImg" alt="Memory" />
    <video id="slideVid" controls playsinline style="display:none;"></video>
    <div class="reel-shimmer"></div>
    <div class="reel-vignette"></div>
    <div class="reel-caption-box">
      <div class="reel-cap-text" id="slideCap"></div>
    </div>
  </div>
  <div class="nav-row">
    <button class="pill-btn" onclick="manualMove(-1)">◀</button>
    <button class="pill-btn" id="reelToggleBtn" onclick="toggleReelPlay()">⏸ Pause</button>
    <span class="pill-btn" id="slideIdxLabel">1 / 1</span>
    <button class="pill-btn" onclick="manualMove(1)">▶</button>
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
let PAYLOAD = {{ message: '', photos: [], captions: [], song: '', audio_file: '', audio_mime: 'audio/mpeg', video_file: '', video_mime: 'video/mp4' }};
let SLIDES = [];
let DECRYPTED_AUDIO_URL = '';
let curStep = 1, poppedCount = 0, slideIdx = 0, giftTaps = 0, enteredPin = '';
let reelTimer = null, reelPlaying = true;

document.getElementById('welcomeTitle').textContent = DATA.occasion + ', ' + DATA.names;
document.getElementById('candleTitle').textContent = 'Make a wish, ' + DATA.names;
document.getElementById('bouquetOccTag').textContent = DATA.occasion + ' ' + DATA.names;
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

    subEl.textContent = '🔓 Decrypting private photos, video & song...';
    const rawPhotos = PAYLOAD.photos || [];
    const caps = PAYLOAD.captions || [];
    const photoUrls = await Promise.all(
      rawPhotos.map(f => DATA.media_encrypted ? decryptEncAsset(f, 'image/jpeg', aesKey) : Promise.resolve(f + '?v=' + (DATA.v || '1')))
    );
    SLIDES = photoUrls.map((u, idx) => ({{ type: 'img', url: u, cap: caps[idx] || DATA.occasion }}));

    if (PAYLOAD.video_file) {{
      const vUrl = DATA.media_encrypted
        ? await decryptEncAsset(PAYLOAD.video_file, PAYLOAD.video_mime || 'video/mp4', aesKey)
        : (PAYLOAD.video_file + '?v=' + (DATA.v || '1'));
      SLIDES.push({{ type: 'vid', url: vUrl, cap: caps[photoUrls.length] || (DATA.occasion + ' Video') }});
    }}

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
    ca.volume = 0.85;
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
  const caps = PAYLOAD.captions || [];
  SLIDES = (PAYLOAD.photos || []).map((f, idx) => ({{ type: 'img', url: f + '?v=' + (DATA.v || '1'), cap: caps[idx] || DATA.occasion }}));
  if (PAYLOAD.video_file) SLIDES.push({{ type: 'vid', url: PAYLOAD.video_file + '?v=' + (DATA.v || '1'), cap: caps[SLIDES.length] || (DATA.occasion + ' Video') }});
  if (PAYLOAD.audio_file) DECRYPTED_AUDIO_URL = PAYLOAD.audio_file + '?v=' + (DATA.v || '1');
  initUnlocked();
}}

function stopReelTimer() {{
  if (reelTimer) {{
    clearTimeout(reelTimer);
    reelTimer = null;
  }}
}}

function goStep(n) {{
  stopReelTimer();
  const vidEl = document.getElementById('slideVid');
  if (vidEl && !vidEl.paused) vidEl.pause();
  if (n === 5 && !SLIDES.length) n = 6;
  curStep = n;
  document.querySelectorAll('.screen').forEach(s => s.classList.remove('active'));
  document.getElementById('step' + n).classList.add('active');
  document.getElementById('backBtn').style.visibility = n > 1 ? 'visible' : 'hidden';
  const sc = document.getElementById('stepCounter');
  if (n === 2) {{ sc.style.display = 'inline-block'; sc.textContent = poppedCount + '/4 Popped'; }}
  else sc.style.display = 'none';
  if (n === 5) {{
    reelPlaying = true;
    document.getElementById('reelToggleBtn').textContent = '⏸ Pause';
    renderSlide();
  }}
  window.scrollTo(0, 0);
}}

function prevStep() {{
  if (curStep <= 1) return;
  let prev = curStep - 1;
  if (prev === 5 && !SLIDES.length) prev = 4;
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

function updateReelBars(activeIdx, animateFill) {{
  const barsWrap = document.getElementById('reelBars');
  barsWrap.innerHTML = '';
  for (let i = 0; i < SLIDES.length; i++) {{
    const bg = document.createElement('div');
    bg.className = 'reel-bar-bg';
    const fill = document.createElement('div');
    fill.className = 'reel-bar-fill';
    if (i < activeIdx) {{
      fill.style.width = '100%';
    }} else if (i === activeIdx) {{
      fill.style.width = animateFill ? '0%' : '100%';
      if (animateFill) {{
        requestAnimationFrame(() => {{
          requestAnimationFrame(() => {{
            fill.style.transition = 'width 4s linear';
            fill.style.width = '100%';
          }});
        }});
      }}
    }}
    bg.appendChild(fill);
    barsWrap.appendChild(bg);
  }}
}}

function renderSlide() {{
  if (!SLIDES.length) return;
  stopReelTimer();
  slideIdx = (slideIdx + SLIDES.length) % SLIDES.length;
  const item = SLIDES[slideIdx];
  const imgEl = document.getElementById('slideImg');
  const vidEl = document.getElementById('slideVid');
  const capEl = document.getElementById('slideCap');

  capEl.style.animation = 'none';
  void capEl.offsetWidth;
  capEl.style.animation = 'capRise 0.65s ease';
  capEl.textContent = item.cap;
  document.getElementById('slideIdxLabel').textContent = (slideIdx + 1) + ' / ' + SLIDES.length;

  if (item.type === 'vid') {{
    imgEl.style.display = 'none';
    vidEl.style.display = 'block';
    vidEl.src = item.url;
    updateReelBars(slideIdx, false);
    vidEl.onended = () => {{
      if (curStep === 5 && reelPlaying) {{
        slideIdx++;
        renderSlide();
      }}
    }};
    vidEl.play().catch(() => {{}});
  }} else {{
    if (!vidEl.paused) vidEl.pause();
    vidEl.style.display = 'none';
    imgEl.style.display = 'block';
    imgEl.className = '';
    imgEl.src = item.url;
    void imgEl.offsetWidth;
    imgEl.className = 'anim-kb-' + (slideIdx % 3);

    updateReelBars(slideIdx, reelPlaying && SLIDES.length > 1);
    if (reelPlaying && SLIDES.length > 1) {{
      reelTimer = setTimeout(() => {{
        if (curStep === 5 && reelPlaying) {{
          slideIdx++;
          renderSlide();
        }}
      }}, 4000);
    }}
  }}
}}

function toggleReelPlay() {{
  reelPlaying = !reelPlaying;
  document.getElementById('reelToggleBtn').textContent = reelPlaying ? '⏸ Pause' : '▶ Play';
  if (reelPlaying) renderSlide();
  else stopReelTimer();
}}

function manualMove(dir) {{
  slideIdx += dir;
  renderSlide();
}}

let touchX = 0;
const pCard = document.getElementById('polaroidCard');
pCard.addEventListener('touchstart', e => {{ touchX = e.changedTouches[0].screenX; }});
pCard.addEventListener('touchend', e => {{
  const dx = e.changedTouches[0].screenX - touchX;
  if (Math.abs(dx) > 35) manualMove(dx < 0 ? 1 : -1);
}});

let letterOpened = false;
function openLetter() {{
  if (letterOpened) return;
  letterOpened = true;
  document.getElementById('envTrigger').style.display = 'none';
  const sheet = document.getElementById('letterSheet');
  sheet.classList.add('open');
  const bodyMsg = PAYLOAD.message || '';
  const hasUrdu = /[\\u0600-\\u06FF]/.test(bodyMsg);
  if (hasUrdu) sheet.classList.add('rtl-urdu');
  const fullText = hasUrdu
    ? (bodyMsg + '\\n\\nڈھیروں دعاؤں کے ساتھ ✨')
    : ('Dear ' + DATA.names + ',\\n\\n' + bodyMsg + '\\n\\nWith warm wishes ✨');
  const target = document.getElementById('typedMessage');
  let i = 0;
  const iv = setInterval(() => {{
    target.textContent += fullText.charAt(i);
    i++;
    if (i >= fullText.length) {{ clearInterval(iv); document.getElementById('letterNext').style.display = 'inline-block'; }}
  }}, 24);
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
  poppedCount = 0; candleOut = false; slideIdx = 0; giftTaps = 0; letterOpened = false;
  document.querySelectorAll('.balloon-slot').forEach(b => b.classList.remove('popped'));
  document.getElementById('balloonNext').style.display = 'none';
  document.getElementById('candleFlame').style.display = 'block';
  document.getElementById('wishText').textContent = '';
  document.getElementById('micBtn').style.display = 'inline-block';
  document.getElementById('micBtn').textContent = '💨 Blow into the mic';
  document.getElementById('candleNext').style.display = 'none';
  document.getElementById('envTrigger').style.display = 'flex';
  document.getElementById('letterSheet').classList.remove('open', 'rtl-urdu');
  document.getElementById('typedMessage').textContent = '';
  document.getElementById('letterNext').style.display = 'none';
  document.getElementById('giftPromptBox').style.display = 'block';
  document.getElementById('giftTapNum').textContent = '0';
  document.getElementById('finalCard').style.display = 'none';
  goStep(1);
}}

/* Warm Romantic Piano + Soft Pad Engine */
let audioCtx = null, melTimer = null, musicOn = false, chordStep = 0;
const CHORDS = [
  [261.63, 329.63, 392.00, 493.88],
  [220.00, 261.63, 329.63, 392.00],
  [174.61, 220.00, 261.63, 329.63],
  [196.00, 246.94, 293.66, 392.00]
];

function playPianoNote(freq, delaySec, durSec, peakGain) {{
  if (!audioCtx || !musicOn) return;
  const now = audioCtx.currentTime + delaySec;
  const osc1 = audioCtx.createOscillator();
  const osc2 = audioCtx.createOscillator();
  const gain = audioCtx.createGain();

  osc1.type = 'triangle';
  osc1.frequency.setValueAtTime(freq, now);
  osc2.type = 'sine';
  osc2.frequency.setValueAtTime(freq * 2, now);

  const subGain = audioCtx.createGain();
  subGain.gain.setValueAtTime(0.18, now);
  osc2.connect(subGain);

  gain.gain.setValueAtTime(0.0001, now);
  gain.gain.linearRampToValueAtTime(peakGain, now + 0.06);
  gain.gain.exponentialRampToValueAtTime(0.0001, now + durSec);

  osc1.connect(gain);
  subGain.connect(gain);
  gain.connect(audioCtx.destination);

  osc1.start(now);
  osc2.start(now);
  osc1.stop(now + durSec + 0.05);
  osc2.stop(now + durSec + 0.05);
}}

function playRomanticBar() {{
  if (!musicOn) return;
  const ch = CHORDS[chordStep % CHORDS.length];
  chordStep++;
  playPianoNote(ch[0], 0.00, 2.3, 0.045);
  playPianoNote(ch[1], 0.42, 1.9, 0.036);
  playPianoNote(ch[2], 0.84, 1.6, 0.036);
  playPianoNote(ch[3], 1.26, 1.5, 0.042);
  playPianoNote(ch[2], 1.68, 1.2, 0.030);
}}

function startMelody() {{
  if (musicOn) return;
  const ca = document.getElementById('customAudio');
  if (DECRYPTED_AUDIO_URL && ca.src) {{
    ca.play().then(() => {{
      musicOn = true;
      document.getElementById('musicBtn').textContent = '🔊
