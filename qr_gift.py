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
EXPIRY_DAYS = 45
MAX_PHOTOS = 15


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


def slugify(text):
    clean = re.sub(r"[^a-zA-Z0-9]+", "-", (text or "gift").lower()).strip("-")
    rand_id = "".join(secrets.choice(string.ascii_lowercase + string.digits) for _ in range(6))
    return f"{clean[:22]}-{rand_id}" if clean else f"gift-{rand_id}"


def parse_order_text(raw_text):
    text = (raw_text or "").strip()
    names = ""
    occasion = "Happy Birthday"
    pin_code = ""
    song_url = ""
    message = ""

    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    unmatched = []
    for ln in lines:
        m_name = re.match(r"^(?:names?|couple|to)\s*[:=\-]\s*(.+)$", ln, flags=re.IGNORECASE)
        m_occ = re.match(r"^(?:occasion|title|event)\s*[:=\-]\s*(.+)$", ln, flags=re.IGNORECASE)
        m_pin = re.match(r"^(?:pin|code|passcode|password|pass)\s*[:=\-\s]\s*([0-9]{4,8})$", ln, flags=re.IGNORECASE)
        m_song = re.match(r"^(?:song|music|link)\s*[:=\-]\s*(.+)$", ln, flags=re.IGNORECASE)
        m_msg = re.match(r"^(?:message|msg|note|letter)\s*[:=\-]\s*(.+)$", ln, flags=re.IGNORECASE)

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
            "You are a sweet soul, super loyal, and my favorite person. "
            "Every moment with you is precious. On your special day, I wish you all the happiness, "
            "love, and joy that you deserve!"
        )

    return names.strip(), occasion.strip(), pin_code.strip(), song_url.strip(), message.strip()


def download_and_optimize_photos(attachments, gift_dir):
    saved_files = []
    for att in (attachments or [])[:MAX_PHOTOS]:
        url = att.get("url") or ""
        size = int(att.get("size") or 0)
        if not url or size > 25 * 1024 * 1024:
            continue
        for attempt in range(2):
            try:
                r = requests.get(url, timeout=35)
                if r.status_code == 200 and len(r.content) > 500:
                    img = Image.open(BytesIO(r.content)).convert("RGB")
                    img.thumbnail((1200, 1600), Image.Resampling.LANCZOS)
                    rand_name = f"img_{secrets.token_hex(8)}.jpg"
                    out_path = os.path.join(gift_dir, rand_name)
                    img.save(out_path, format="JPEG", quality=85, optimize=True)
                    saved_files.append(rand_name)
                    break
            except Exception as e:
                print(f"Photo retry {attempt + 1}:", e)
                time.sleep(1.0)
    return saved_files


def encrypt_secret_payload(secret_dict, pin_code):
    raw_bytes = json.dumps(secret_dict).encode("utf-8")
    salt = os.urandom(16)
    iv = os.urandom(12)
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=100000)
    key = kdf.derive(pin_code.encode("utf-8"))
    ct = AESGCM(key).encrypt(iv, raw_bytes, None)
    return {
        "encrypted": True,
        "pin_len": len(pin_code),
        "salt": base64.b64encode(salt).decode("ascii"),
        "iv": base64.b64encode(iv).decode("ascii"),
        "ct": base64.b64encode(ct).decode("ascii"),
    }


def build_gift_html(names, occasion, message, pin_code, song_url, photo_files, expires_ts, build_ts):
    secret_obj = {"message": message, "photos": photo_files, "song": song_url}
    if pin_code:
        sec_block = encrypt_secret_payload(secret_obj, pin_code)
    else:
        sec_block = {"encrypted": False, "pin_len": 4, "payload": secret_obj}

    cfg = json.dumps({
        "names": names,
        "occasion": occasion,
        "expires_ts": expires_ts,
        "v": build_ts,
        **sec_block,
    })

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
    background: linear-gradient(180deg, #ffe4ec 0%, #ffd1e0 48%, #ffc2d6 100%);
    color: #7a1c42; min-height: 100vh; overflow-x: hidden; text-align: center;
  }}
  canvas#fx {{ position: fixed; inset: 0; width: 100%; height: 100%; pointer-events: none; z-index: 1; }}
  .topbar {{
    position: fixed; top: 12px; left: 14px; right: 14px; z-index: 30;
    display: flex; justify-content: space-between; align-items: center; pointer-events: none;
  }}
  .pill-btn {{
    pointer-events: auto; background: rgba(255,255,255,0.88); color: #b81d58;
    border: 1px solid rgba(219,39,119,0.25); border-radius: 999px; padding: 7px 14px;
    font-size: 13px; font-weight: 600; cursor: pointer; box-shadow: 0 4px 14px rgba(184,29,88,0.12);
  }}
  .screen {{
    display: none; position: relative; z-index: 5; max-width: 440px; min-height: 100vh;
    margin: 0 auto; padding: 66px 20px 36px; flex-direction: column; align-items: center; justify-content: center;
    animation: fadeUp 0.55s ease;
  }}
  .screen.active {{ display: flex; }}
  @keyframes fadeUp {{ from {{ opacity: 0; transform: translateY(14px); }} to {{ opacity: 1; transform: translateY(0); }} }}
  h1, h2, .script-title {{
    font-family: 'Playfair Display', Georgia, serif; font-style: italic;
    color: #b81d58; line-height: 1.25;
  }}
  .script-title {{ font-size: 2.05rem; margin-bottom: 12px; }}
  .sub-text {{ color: #9d174d; font-size: 0.95rem; margin-bottom: 18px; }}
  .cta-btn {{
    background: linear-gradient(135deg, #ec4899, #db2777); color: #fff; border: none;
    border-radius: 999px; padding: 13px 32px; font-size: 1rem; font-weight: 600;
    cursor: pointer; box-shadow: 0 10px 24px rgba(219,39,119,0.35); margin-top: 14px;
    transition: transform 0.15s;
  }}
  .cta-btn:active {{ transform: scale(0.96); }}

  /* PASSCODE LOCK SCREEN */
  #lockScreen {{
    position: fixed; inset: 0; z-index: 60;
    background: radial-gradient(circle at top, #591c38 0%, #2a0a18 85%);
    color: #fff; display: none; flex-direction: column; align-items: center; justify-content: center; padding: 24px;
  }}
  .padlock-icon {{ font-size: 56px; margin-bottom: 8px; filter: drop-shadow(0 8px 18px rgba(244,114,182,0.45)); }}
  .pin-boxes {{ display: flex; gap: 10px; margin: 16px 0 8px; }}
  .pin-box {{
    width: 46px; height: 52px; border-radius: 12px; background: rgba(255,255,255,0.12);
    border: 2px solid #f472b6; display: flex; align-items: center; justify-content: center;
    font-size: 1.5rem; font-weight: 700; color: #fbcfe8;
  }}
  .keypad {{ display: grid; grid-template-columns: repeat(3, 68px); gap: 12px; margin-top: 18px; }}
  .key-btn {{
    height: 58px; border-radius: 50%; border: 1.5px solid rgba(251,207,232,0.35);
    background: rgba(255,255,255,0.1); color: #fff; font-size: 1.35rem; font-weight: 600;
    cursor: pointer; backdrop-filter: blur(4px);
  }}
  .key-btn:active {{ background: #ec4899; }}

  /* BALLOONS GAME */
  .balloon-grid {{ display: grid; grid-template-columns: repeat(2, 130px); gap: 22px; margin: 16px 0; }}
  .balloon-slot {{
    height: 150px; display: flex; align-items: center; justify-content: center; position: relative; cursor: pointer;
  }}
  .balloon {{
    width: 92px; height: 112px; border-radius: 50% 50% 48% 48%; position: relative;
    box-shadow: inset -10px -12px 20px rgba(0,0,0,0.12), 0 12px 22px rgba(184,29,88,0.18);
    animation: floatB 2.6s ease-in-out infinite alternate; transition: transform 0.25s, opacity 0.25s;
  }}
  .balloon::after {{
    content: ''; position: absolute; bottom: -26px; left: 50%; width: 2px; height: 26px; background: rgba(157,23,77,0.45);
  }}
  @keyframes floatB {{ from {{ transform: translateY(0); }} to {{ transform: translateY(-10px); }} }}
  .balloon-word {{
    font-family: 'Playfair Display', serif; font-style: italic; font-size: 1.55rem; font-weight: 700;
    color: #b81d58; opacity: 0; transform: scale(0.6); transition: all 0.35s ease;
  }}
  .balloon-slot.popped .balloon {{ transform: scale(1.4); opacity: 0; pointer-events: none; }}
  .balloon-slot.popped .balloon-word {{ opacity: 1; transform: scale(1); position: absolute; }}

  /* CANDLE BLOW */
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
    border-radius: 18px 18px 12px 12px; margin: 34px auto 0; box-shadow: 0 14px 28px rgba(184,29,88,0.22);
    border-top: 14px solid #ffffff;
  }}

  /* ROSE BOUQUET */
  .bouquet-stage {{ position: relative; width: 100%; max-width: 380px; min-height: 330px; margin: 8px auto; display: flex; align-items: center; justify-content: center; }}
  .bouquet-center {{ font-size: 120px; filter: drop-shadow(0 14px 24px rgba(184,29,88,0.28)); z-index: 2; }}
  .love-tag {{
    position: absolute; background: rgba(255,255,255,0.92); color: #9d174d;
    padding: 7px 12px; border-radius: 14px; font-size: 11.5px; font-weight: 600;
    box-shadow: 0 6px 16px rgba(184,29,88,0.14); border: 1px solid rgba(244,114,182,0.4); max-width: 145px; z-index: 3;
  }}

  /* POLAROID SWIPE DECK */
  .polaroid {{
    width: 100%; max-width: 330px; background: #fff; padding: 14px 14px 22px; border-radius: 16px;
    box-shadow: 0 18px 38px rgba(136,19,55,0.22); margin: 10px auto; touch-action: pan-y;
  }}
  .polaroid img {{ width: 100%; aspect-ratio: 3 / 4; object-fit: cover; border-radius: 10px; background: #ffe4ec; }}
  .polaroid-cap {{ font-family: 'Playfair Display', serif; font-style: italic; font-size: 1.25rem; color: #b81d58; margin-top: 12px; }}
  .nav-row {{ display: flex; gap: 12px; justify-content: center; margin-top: 12px; }}

  /* ENVELOPE + TYPEWRITER LETTER */
  .env-card {{
    width: 280px; height: 185px; background: linear-gradient(145deg, #fff, #ffe4ec);
    border: 2.5px solid #e11d48; border-radius: 16px; position: relative; cursor: pointer;
    box-shadow: 0 16px 34px rgba(184,29,88,0.22); display: flex; flex-direction: column;
    align-items: center; justify-content: center; margin: 16px auto;
  }}
  .letter-sheet {{
    display: none; width: 100%; background: #fffdf9; border: 1.5px solid #f9a8d4; border-radius: 18px;
    padding: 22px 18px; text-align: left; box-shadow: 0 16px 36px rgba(136,19,55,0.18);
    font-family: 'Playfair Display', Georgia, serif; font-style: italic; font-size: 1.05rem;
    line-height: 1.75; color: #6b1438; position: relative; min-height: 240px;
  }}
  .letter-sheet.open {{ display: block; }}

  /* GIFT BOX TAP */
  .gift-box {{ font-size: 110px; cursor: pointer; user-select: none; transition: transform 0.15s; margin: 14px 0; }}
  .gift-box:active {{ transform: scale(1.14) rotate(-6deg); }}
  .tap-badge {{
    display: inline-flex; align-items: center; justify-content: center; width: 34px; height: 34px;
    border-radius: 50%; background: #ec4899; color: #fff; font-weight: 700; font-size: 1rem;
  }}
  .final-card {{
    display: none; background: rgba(255,255,255,0.92); border-radius: 22px; padding: 24px 18px;
    box-shadow: 0 18px 40px rgba(184,29,88,0.22); border: 2px solid #f472b6; width: 100%;
  }}
</style>
</head>
<body>
<canvas id="fx"></canvas>

<div class="topbar">
  <button class="pill-btn" id="backBtn" onclick="prevStep()" style="visibility:hidden;">← Back</button>
  <span class="pill-btn" id="stepCounter" style="display:none;">0/4</span>
  <button class="pill-btn" id="musicBtn" onclick="toggleMusic()">🎵 Music</button>
</div>

<!-- EXPIRED -->
<div id="expiredScreen" class="screen">
  <div class="script-title">This Keepsake Has Expired</div>
  <p class="sub-text">For privacy, digital gift pages automatically close after {EXPIRY_DAYS} days.</p>
</div>

<!-- PASSCODE LOCK -->
<div id="lockScreen">
  <div class="padlock-icon">💗🔒</div>
  <div style="letter-spacing:2px;font-size:12px;color:#f9a8d4;font-weight:600;">ENTER PASSCODE</div>
  <div class="pin-boxes" id="pinBoxes"></div>
  <p style="color:#fbcfe8;font-size:0.85rem;">Something special is waiting for you</p>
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

<!-- STEP 1: WELCOME -->
<div id="step1" class="screen">
  <div class="script-title" id="welcomeTitle"></div>
  <div style="font-size:105px;margin:10px 0;filter:drop-shadow(0 12px 20px rgba(219,39,119,0.25));">🧸🎂🐻‍❄️</div>
  <p class="sub-text" style="font-weight:600;margin-top:8px;">Are you excited for what's next?</p>
  <button class="cta-btn" onclick="goStep(2)">Yes ✨</button>
</div>

<!-- STEP 2: POP ALL 4 BALLOONS -->
<div id="step2" class="screen">
  <div class="script-title">Pop all 4 balloons</div>
  <div class="balloon-grid">
    <div class="balloon-slot" onclick="popBalloon(this, 0)">
      <div class="balloon" style="background:linear-gradient(135deg,#93c5fd,#3b82f6);"></div>
      <span class="balloon-word">You</span>
    </div>
    <div class="balloon-slot" onclick="popBalloon(this, 1)">
      <div class="balloon" style="background:linear-gradient(135deg,#f9a8d4,#ec4899);"></div>
      <span class="balloon-word">are</span>
    </div>
    <div class="balloon-slot" onclick="popBalloon(this, 2)">
      <div class="balloon" style="background:linear-gradient(135deg,#6ee7b7,#10b981);"></div>
      <span class="balloon-word">so</span>
    </div>
    <div class="balloon-slot" onclick="popBalloon(this, 3)">
      <div class="balloon" style="background:linear-gradient(135deg,#c4b5fd,#8b5cf6);"></div>
      <span class="balloon-word">special</span>
    </div>
  </div>
  <button class="cta-btn" id="balloonNext" style="display:none;" onclick="goStep(3)">Continue →</button>
</div>

<!-- STEP 3: BLOW THE CANDLE -->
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

<!-- STEP 4: ROSE BOUQUET -->
<div id="step4" class="screen">
  <div class="script-title">Your Rose Bouquet 🌹</div>
  <div class="bouquet-stage">
    <div class="love-tag" style="top:14px;left:4px;">Forever yours 🤍</div>
    <div class="love-tag" style="top:14px;right:4px;">You make my world beautiful</div>
    <div class="love-tag" style="top:135px;left:0px;">You are my sunshine ☀️</div>
    <div class="love-tag" style="top:135px;right:0px;" id="bouquetOccTag"></div>
    <div class="bouquet-center">💐</div>
    <div class="love-tag" style="bottom:16px;left:8px;">I'm lucky to have you 🥺</div>
    <div class="love-tag" style="bottom:16px;right:8px;">You are my favorite person 💕</div>
  </div>
  <button class="cta-btn" onclick="goStep(5)">Continue →</button>
</div>

<!-- STEP 5: SWEET MOMENTS PHOTO CARDS -->
<div id="step5" class="screen">
  <div class="script-title">Some Sweet Moments</div>
  <p class="sub-text" style="margin-bottom:6px;">(Swipe or tap cards)</p>
  <div class="polaroid" id="polaroidCard">
    <img id="slideImg" alt="Memory" />
    <div class="polaroid-cap" id="slideCap"></div>
  </div>
  <div class="nav-row">
    <button class="pill-btn" onclick="movePhoto(-1)">◀ Prev</button>
    <span class="pill-btn" id="photoIdxLabel">1 / 1</span>
    <button class="pill-btn" onclick="movePhoto(1)">Next ▶</button>
  </div>
  <button class="cta-btn" onclick="goStep(6)">Open Secret Letter →</button>
</div>

<!-- STEP 6: MESSAGE FROM MY HEART -->
<div id="step6" class="screen">
  <div class="script-title">A Message From My Heart</div>
  <div class="env-card" id="envTrigger" onclick="openLetter()">
    <div style="font-size:64px;">💌</div>
    <p style="font-weight:600;color:#b81d58;margin-top:8px;">Tap to Open Envelope</p>
  </div>
  <div class="letter-sheet" id="letterSheet">
    <div style="text-align:right;color:#ec4899;font-size:20px;">💗</div>
    <div id="typedMessage" style="white-space:pre-line;"></div>
  </div>
  <button class="cta-btn" id="letterNext" style="display:none;" onclick="goStep(7)">One last surprise →</button>
</div>

<!-- STEP 7: ONE LAST THING GIFT BOX -->
<div id="step7" class="screen">
  <div id="giftPromptBox">
    <div class="script-title">One Last Thing...</div>
    <p class="sub-text">Tap the gift 3 times</p>
    <div class="gift-box" onclick="tapGift()">🎁</div>
    <div><span class="tap-badge" id="giftTapNum">0</span></div>
  </div>
  <div class="final-card" id="finalCard">
    <div style="font-size:96px;margin-bottom:8px;">🐰🎂🧸</div>
    <div class="script-title" style="font-size:1.7rem;">Lots of love for you ❤️</div>
    <p class="sub-text" id="finalWishLine" style="font-style:italic;"></p>
    <a id="songLinkBtn" class="cta-btn" target="_blank" rel="noopener" style="display:none;text-decoration:none;margin-right:8px;">🎵 Play Dedicated Song</a>
    <button class="cta-btn" onclick="replayAll()">↻ Replay</button>
  </div>
</div>

<script>
const DATA = {cfg};
let PAYLOAD = {{ message: '', photos: [], song: '' }};
let curStep = 1, poppedCount = 0, photoIdx = 0, giftTaps = 0, enteredPin = '';

document.getElementById('welcomeTitle').textContent = DATA.occasion + ', ' + DATA.names;
document.getElementById('candleTitle').textContent = 'Blow the candle, ' + DATA.names;
document.getElementById('bouquetOccTag').textContent = DATA.occasion + ' ' + DATA.names + ' ❤️';
document.getElementById('slideCap').textContent = DATA.occasion + '! 🎂';
document.getElementById('finalWishLine').textContent = 'Once again, ' + DATA.occasion + ' ' + DATA.names + '!';

// Render PIN boxes
const pinBoxesEl = document.getElementById('pinBoxes');
const pinLen = DATA.pin_len || 4;
for (let i = 0; i < pinLen; i++) {{
  const b = document.createElement('div');
  b.className = 'pin-box';
  b.id = 'pbox_' + i;
  pinBoxesEl.appendChild(b);
}}

function updatePinUI() {{
  for (let i = 0; i < pinLen; i++) {{
    document.getElementById('pbox_' + i).textContent = enteredPin[i] ? '•' : '';
  }}
}}
function pressDigit(d) {{
  if (enteredPin.length >= pinLen) return;
  enteredPin += d;
  updatePinUI();
  if (enteredPin.length === pinLen) verifyPin();
}}
function delDigit() {{ enteredPin = enteredPin.slice(0, -1); updatePinUI(); }}
function clearPin() {{ enteredPin = ''; updatePinUI(); document.getElementById('pinErr').textContent = ''; }}

function b64ToBuf(b64) {{
  const bin = atob(b64), arr = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) arr[i] = bin.charCodeAt(i);
  return arr;
}}

async function verifyPin() {{
  const errEl = document.getElementById('pinErr');
  try {{
    const baseKey = await window.crypto.subtle.importKey('raw', new TextEncoder().encode(enteredPin), 'PBKDF2', false, ['deriveKey']);
    const aesKey = await window.crypto.subtle.deriveKey(
      {{ name: 'PBKDF2', salt: b64ToBuf(DATA.salt), iterations: 100000, hash: 'SHA-256' }},
      baseKey, {{ name: 'AES-GCM', length: 256 }}, false, ['decrypt']
    );
    const plainBuf = await window.crypto.subtle.decrypt({{ name: 'AES-GCM', iv: b64ToBuf(DATA.iv) }}, aesKey, b64ToBuf(DATA.ct));
    PAYLOAD = JSON.parse(new TextDecoder().decode(plainBuf));
    document.getElementById('lockScreen').style.display = 'none';
    initUnlocked();
  }} catch (e) {{
    errEl.textContent = 'Wrong Passcode — Try Again';
    setTimeout(clearPin, 650);
  }}
}}

function initUnlocked() {{
  if (PAYLOAD.song && PAYLOAD.song.startsWith('http')) {{
    const sb = document.getElementById('songLinkBtn');
    sb.href = PAYLOAD.song;
    sb.style.display = 'inline-block';
  }}
  goStep(1);
  startMelody();
}}

if (DATA.expires_ts && (Date.now() / 1000) > DATA.expires_ts) {{
  document.getElementById('expiredScreen').classList.add('active');
}} else if (DATA.encrypted) {{
  document.getElementById('lockScreen').style.display = 'flex';
}} else {{
  PAYLOAD = DATA.payload || PAYLOAD;
  initUnlocked();
}}

function goStep(n) {{
  if (n === 5 && !(PAYLOAD.photos && PAYLOAD.photos.length)) n = 6;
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
  if (prev === 5 && !(PAYLOAD.photos && PAYLOAD.photos.length)) prev = 4;
  goStep(prev);
}}

function popBalloon(el, idx) {{
  if (el.classList.contains('popped')) return;
  el.classList.add('popped');
  poppedCount++;
  document.getElementById('stepCounter').textContent = poppedCount + '/4 Popped';
  burstConfetti(28);
  if (poppedCount >= 4) {{
    document.getElementById('balloonNext').style.display = 'inline-block';
  }}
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
      if (avg > 42) {{
        clearInterval(chk);
        stream.getTracks().forEach(t => t.stop());
        blowOutCandle();
      }}
    }}, 120);
  }} catch (e) {{
    blowOutCandle();
  }}
}}

function renderPhoto() {{
  const list = PAYLOAD.photos || [];
  if (!list.length) return;
  photoIdx = (photoIdx + list.length) % list.length;
  const img = document.getElementById('slideImg');
  const rawSrc = list[photoIdx];
  img.src = rawSrc + '?v=' + (DATA.v || '1');
  let retries = 0;
  img.onerror = () => {{
    if (retries < 3) {{ retries++; setTimeout(() => {{ img.src = rawSrc + '?r=' + Date.now(); }}, 1200); }}
  }};
  document.getElementById('photoIdxLabel').textContent = (photoIdx + 1) + ' / ' + list.length;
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
  const fullText = 'Dear ' + DATA.names + ',\\n\\n' + (PAYLOAD.message || '') + '\\n\\nWith love and best wishes ❤️';
  const target = document.getElementById('typedMessage');
  let i = 0;
  const iv = setInterval(() => {{
    target.textContent += fullText.charAt(i);
    i++;
    if (i >= fullText.length) {{
      clearInterval(iv);
      document.getElementById('letterNext').style.display = 'inline-block';
    }}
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

// Soft Romantic Piano Loop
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
  try {{
    audioCtx = audioCtx || new (window.AudioContext || window.webkitAudioContext)();
    if (audioCtx.state === 'suspended') audioCtx.resume();
    musicOn = true; document.getElementById('musicBtn').textContent = '🔊 Mute';
    playTone(NOTES[stepN++ % NOTES.length]);
    melTimer = setInterval(() => {{ if (musicOn) playTone(NOTES[stepN++ % NOTES.length]); }}, 520);
  }} catch (e) {{}}
}}
function toggleMusic() {{
  if (!musicOn) startMelody();
  else {{ musicOn = false; if (melTimer) clearInterval(melTimer); document.getElementById('musicBtn').textContent = '🎵 Music'; }}
}}

// Floating Hearts + Confetti Canvas
const cvs = document.getElementById('fx'), ctx = cvs.getContext('2d');
let W, H, particles = [];
function resize() {{ W = cvs.width = window.innerWidth; H = cvs.height = window.innerHeight; }}
window.addEventListener('resize', resize); resize();
function burstConfetti(count) {{
  const cols = ['#ec4899', '#f43f5e', '#fbbf24', '#38bdf8', '#a855f7', '#10b981'];
  for (let i = 0; i < count; i++) {{
    particles.push({{
      x: W * 0.5, y: H * 0.42,
      vx: (Math.random() - 0.5) * 9, vy: (Math.random() - 0.7) * 9,
      sz: Math.random() * 6 + 4, col: cols[i % cols.length], life: 1, type: 'conf'
    }});
  }}
}}
setInterval(() => {{
  particles.push({{
    x: Math.random() * W, y: H + 10, vx: (Math.random() - 0.5) * 0.8, vy: -(Math.random() * 1.4 + 0.7),
    sz: Math.random() * 10 + 10, col: 'rgba(236,72,153,0.22)', life: 1, type: 'heart'
  }});
}}, 650);
function anim() {{
  ctx.clearRect(0, 0, W, H);
  for (let i = particles.length - 1; i >= 0; i--) {{
    const p = particles[i];
    p.x += p.vx; p.y += p.vy;
    if (p.type === 'conf') {{ p.vy += 0.18; p.life -= 0.016; ctx.fillStyle = p.col; ctx.globalAlpha = Math.max(0, p.life); ctx.fillRect(p.x, p.y, p.sz, p.sz * 0.6); }}
    else {{ ctx.fillStyle = p.col; ctx.globalAlpha = 1; ctx.font = p.sz + 'px serif'; ctx.fillText('❤', p.x, p.y); if (p.y < -20) p.life = 0; }}
    if (p.life <= 0) particles.splice(i, 1);
  }}
  ctx.globalAlpha = 1;
  requestAnimationFrame(anim);
}}
anim();
</script>
</body>
</html>"""


def make_luxury_qr_card(live_url, names, occasion, has_pin, out_png):
    W, H = 900, 1350
    card = Image.new("RGB", (W, H), "#2a0a18")
    draw = ImageDraw.Draw(card)
    draw.rectangle([28, 28, W - 28, H - 28], outline="#f472b6", width=5)
    draw.rectangle([44, 44, W - 44, H - 44], outline="#fbcfe8", width=2)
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

    draw_centered(110, "A SECRET INTERACTIVE GIFT", f_sm, "#f9a8d4")
    draw_centered(175, occasion.upper()[:30], f_title, "#ffffff")
    draw_centered(250, f"For: {names[:32]}", f_sub, "#fbcfe8")

    qr = qrcode.QRCode(version=2, error_correction=qrcode.constants.ERROR_CORRECT_H, box_size=14, border=2)
    qr.add_data(live_url)
    qr.make(fit=True)
    qr_img = qr.make_image(fill_color="#2a0a18", back_color="#ffffff").convert("RGB").resize((520, 520))

    qx, qy = (W - 520) // 2, 360
    draw.rectangle([qx - 22, qy - 22, qx + 542, qy + 542], fill="#ffffff", outline="#f472b6", width=8)
    card.paste(qr_img, (qx, qy))

    draw_centered(960, "Scan with Phone Camera to Open", f_sub, "#ffffff")
    if has_pin:
        draw_centered(1030, "Protected with Private Passcode", f_sub, "#f472b6")
    else:
        draw_centered(1030, "Interactive Balloons, Candle & Letter Inside", f_sm, "#fbcfe8")

    draw_centered(1220, "Crafted with Love • Interactive Keepsake Edition", f_sm, "#f9a8d4")
    card.save(out_png)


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


def send_reply_to_discord(token, channel_id, reply_to_id, caption, card_png=None):
    url = f"https://discord.com/api/v10/channels/{channel_id}/messages"
    payload = {"content": caption, "message_reference": {"message_id": reply_to_id}}
    if card_png and os.path.exists(card_png):
        with open(card_png, "rb") as fh:
            requests.post(
                url,
                headers=discord_headers(token),
                data={"payload_json": json.dumps(payload)},
                files={"files[0]": (os.path.basename(card_png), fh, "image/png")},
                timeout=45,
            )
    else:
        requests.post(url, headers=discord_headers(token), json=payload, timeout=20)


def main():
    token = os.getenv("DISCORD_BOT_TOKEN", "").strip()
    channel_id = os.getenv("QR_ORDERS_CHANNEL_ID", "").strip()
    if not token or not channel_id:
        raise RuntimeError("DISCORD_BOT_TOKEN ya QR_ORDERS_CHANNEL_ID secret missing hai.")

    now_ts = int(time.time())
    expires_ts = now_ts + EXPIRY_DAYS * 86400
    cleanup_expired_gifts(now_ts)

    gh_repo = (os.getenv("GITHUB_REPOSITORY") or "").strip()
    owner, repo = gh_repo.split("/", 1) if "/" in gh_repo else ("tiktokAgent", "auto_empires")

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

        names, occasion, pin_code, song_url, message = parse_order_text(content)
        if not names:
            names = "Someone Special"

        slug = slugify(names)
        gift_dir = os.path.join("gifts", slug)
        os.makedirs(gift_dir, exist_ok=True)

        photo_files = download_and_optimize_photos(attachments, gift_dir)
        if not photo_files and "no photo" not in content.lower():
            shutil.rmtree(gift_dir, ignore_errors=True)
            send_reply_to_discord(
                token, channel_id, mid,
                "⚠️ **Koi photo attach nahi hui!** Tasveerein aur client ka text ek hi message mein ikhatta bhej dein."
            )
            processed.append(mid)
            continue

        html_code = build_gift_html(names, occasion, message, pin_code, song_url, photo_files, expires_ts, now_ts)
        with open(os.path.join(gift_dir, "index.html"), "w", encoding="utf-8") as f:
            f.write(html_code)
        with open(os.path.join(gift_dir, "meta.json"), "w", encoding="utf-8") as f:
            json.dump({"names": names, "occasion": occasion, "created_ts": now_ts, "expires_ts": expires_ts}, f)

        live_url = f"https://{owner.lower()}.github.io/{repo}/gifts/{slug}/"
        card_png = f"QR_Gift_{slug}.png"
        make_luxury_qr_card(live_url, names, occasion, bool(pin_code), card_png)

        sec_note = f"AES-256 Passcode (`{pin_code}` — card par hidden hai)" if pin_code else "Open Link (No Passcode)"
        caption = (
            f"🎁 **INTERACTIVE QR GIFT READY!**\n"
            f"• **For:** `{names}` | **Occasion:** `{occasion}`\n"
            f"• **Features:** Passcode Lock + 4 Balloons + Mic Candle + Rose Bouquet + `{len(photo_files)}` Swipe Photos + Typewriter Letter + 3-Tap Gift\n"
            f"• **Privacy:** `{sec_note}`\n"
            f"• **Live Link:** {live_url}"
        )
        send_reply_to_discord(token, channel_id, mid, caption, card_png)
        react_done(token, channel_id, mid)

        processed.append(mid)
        made_count += 1
        time.sleep(1.0)

    save_processed(processed)
    print(f"Done. New QR gifts created: {made_count}")


if __name__ == "__main__":
    main()
