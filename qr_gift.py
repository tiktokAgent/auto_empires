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
    occasion = "Happy New Year 2027"
    pin_code = ""
    song_url = ""
    message = ""

    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    unmatched = []
    for ln in lines:
        m_name = re.match(r"^(?:names?|couple)\s*[:=\-]\s*(.+)$", ln, flags=re.IGNORECASE)
        m_occ = re.match(r"^(?:occasion|title|event)\s*[:=\-]\s*(.+)$", ln, flags=re.IGNORECASE)
        m_pin = re.match(r"^(?:pin|code|password|pass)\s*[:=\-\s]\s*([0-9A-Za-z]{3,10})$", ln, flags=re.IGNORECASE)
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
                pin_code = re.sub(r"[^0-9A-Za-z]", "", parts[2])[:8]
                message = " | ".join(parts[3:])

    if not names and unmatched:
        names = unmatched[0][:40]
        if len(unmatched) > 1 and not message:
            message = "\n".join(unmatched[1:])
    elif unmatched and not message:
        message = "\n".join(unmatched)

    if not message:
        message = "Wishing you endless joy, love, and unforgettable memories!"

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
                print(f"Photo download retry {attempt + 1}:", e)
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
        "salt": base64.b64encode(salt).decode("ascii"),
        "iv": base64.b64encode(iv).decode("ascii"),
        "ct": base64.b64encode(ct).decode("ascii"),
    }


def build_gift_html(names, occasion, message, pin_code, song_url, photo_files, expires_ts, build_ts):
    secret_obj = {"message": message, "photos": photo_files, "song": song_url}
    if pin_code:
        sec_block = encrypt_secret_payload(secret_obj, pin_code)
    else:
        sec_block = {"encrypted": False, "payload": secret_obj}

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
<meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0" />
<meta name="robots" content="noindex, nofollow, noarchive" />
<meta http-equiv="Cache-Control" content="no-cache, no-store, must-revalidate" />
<title>{occasion} — {names}</title>
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{
    font-family: 'Segoe UI', system-ui, -apple-system, sans-serif;
    background: radial-gradient(circle at top, #17203a 0%, #070b14 78%);
    color: #f8fafc; min-height: 100vh; overflow-x: hidden; text-align: center;
  }}
  canvas#fw {{ position: fixed; inset: 0; width: 100%; height: 100%; pointer-events: none; z-index: 1; }}
  .wrap {{ position: relative; z-index: 2; max-width: 480px; margin: 0 auto; padding: 24px 16px 90px; }}
  .badge {{
    display: inline-block; padding: 6px 16px; border-radius: 999px;
    background: rgba(251, 191, 36, 0.14); border: 1px solid rgba(251, 191, 36, 0.45);
    color: #fbbf24; font-size: 11px; letter-spacing: 2px; text-transform: uppercase; margin-bottom: 12px;
  }}
  h1 {{
    font-size: 2rem; line-height: 1.2;
    background: linear-gradient(135deg, #fde68a, #f59e0b, #fef3c7);
    -webkit-background-clip: text; -webkit-text-fill-color: transparent; margin-bottom: 6px;
  }}
  .names {{ font-size: 1.2rem; color: #e2e8f0; font-weight: 600; margin-bottom: 18px; }}
  .reel-stage {{
    position: relative; width: 100%; aspect-ratio: 3 / 4; border-radius: 22px;
    overflow: hidden; background: #0f172a; border: 2px solid rgba(251, 191, 36, 0.55);
    box-shadow: 0 18px 45px rgba(0,0,0,0.6); margin-bottom: 14px; display: none;
  }}
  .reel-slide {{ position: absolute; inset: 0; opacity: 0; transition: opacity 0.9s ease-in-out; pointer-events: none; }}
  .reel-slide.active {{ opacity: 1; z-index: 2; pointer-events: auto; }}
  .reel-slide img {{ width: 100%; height: 100%; object-fit: cover; animation: kenBurns 7s ease-in-out infinite alternate; }}
  @keyframes kenBurns {{ 0% {{ transform: scale(1.0); }} 100% {{ transform: scale(1.11); }} }}
  .reel-bars {{ position: absolute; top: 10px; left: 12px; right: 12px; z-index: 5; display: flex; gap: 5px; }}
  .reel-bar {{ flex: 1; height: 3px; border-radius: 3px; background: rgba(255,255,255,0.28); }}
  .reel-bar.done {{ background: #fbbf24; }}
  .slide-count {{
    position: absolute; top: 20px; right: 14px; z-index: 5;
    background: rgba(15,23,42,0.75); color: #fde68a; font-size: 11px; font-weight: 700;
    padding: 4px 10px; border-radius: 999px; border: 1px solid rgba(251,191,36,0.4);
  }}
  .reel-controls {{ position: absolute; bottom: 12px; left: 12px; right: 12px; z-index: 5; display: flex; justify-content: space-between; }}
  .ctrl-btn {{
    background: rgba(15, 23, 42, 0.78); color: #fde68a; border: 1px solid rgba(251,191,36,0.45);
    border-radius: 999px; padding: 6px 14px; font-size: 12px; font-weight: 600; cursor: pointer;
  }}
  .grid-toggle {{
    display: none; margin: 0 auto 18px; background: rgba(251,191,36,0.15); color: #fde68a;
    border: 1px solid rgba(251,191,36,0.45); border-radius: 999px; padding: 8px 18px;
    font-size: 13px; font-weight: 600; cursor: pointer;
  }}
  .photo-grid {{ display: none; grid-template-columns: 1fr; gap: 14px; margin-bottom: 20px; }}
  .photo-grid.open {{ display: grid; }}
  .photo-grid img {{ width: 100%; border-radius: 16px; border: 1.5px solid rgba(251,191,36,0.4); }}
  .envelope-box {{
    background: linear-gradient(145deg, rgba(30,41,59,0.88), rgba(15,23,42,0.96));
    border: 1.5px solid rgba(251, 191, 36, 0.45); border-radius: 20px; padding: 22px 18px;
    margin-bottom: 18px; box-shadow: 0 15px 35px rgba(0,0,0,0.45); cursor: pointer;
  }}
  .env-icon {{ font-size: 42px; margin-bottom: 8px; }}
  .env-hint {{ color: #fbbf24; font-weight: 600; font-size: 0.95rem; }}
  .secret-msg {{
    display: none; margin-top: 14px; padding-top: 14px; border-top: 1px dashed rgba(251,191,36,0.35);
    font-size: 1.05rem; line-height: 1.65; color: #f1f5f9; white-space: pre-line;
  }}
  .envelope-box.open .secret-msg {{ display: block; animation: fadeIn 0.6s ease; }}
  .song-link {{
    display: none; margin-top: 12px; padding: 12px 20px; border-radius: 14px;
    background: linear-gradient(135deg, #fbbf24, #d97706); color: #0f172a;
    font-weight: 700; text-decoration: none; font-size: 0.95rem;
  }}
  .music-btn {{
    position: fixed; bottom: 16px; right: 16px; z-index: 10; background: #fbbf24; color: #0f172a;
    border: none; border-radius: 999px; padding: 10px 16px; font-weight: 700; font-size: 13px; cursor: pointer;
    box-shadow: 0 6px 20px rgba(251,191,36,0.45);
  }}
  .overlay {{
    position: fixed; inset: 0; z-index: 50; background: rgba(7, 11, 20, 0.99);
    display: none; flex-direction: column; align-items: center; justify-content: center; padding: 24px;
  }}
  .overlay input {{
    width: 200px; text-align: center; font-size: 1.5rem; letter-spacing: 6px;
    padding: 12px; border-radius: 14px; border: 2px solid #fbbf24; background: #1e293b; color: #fff; margin: 16px 0;
  }}
  .overlay button {{
    background: linear-gradient(135deg, #fbbf24, #d97706); color: #0f172a;
    font-weight: 700; border: none; border-radius: 12px; padding: 12px 28px; font-size: 1rem; cursor: pointer;
  }}
  @keyframes fadeIn {{ from {{ opacity: 0; transform: translateY(8px); }} to {{ opacity: 1; transform: translateY(0); }} }}
</style>
</head>
<body>
<canvas id="fw"></canvas>
<div id="expiredOverlay" class="overlay">
  <div class="badge">Privacy Protection</div>
  <h2 style="color:#fde68a;margin-bottom:8px;">This Keepsake Has Expired</h2>
  <p style="color:#94a3b8;max-width:340px;line-height:1.5;">For client privacy, temporary memory pages automatically close after {EXPIRY_DAYS} days.</p>
</div>
<div id="pinOverlay" class="overlay">
  <div class="badge">🔒 AES-256 Encrypted Gift</div>
  <h2 style="color:#fde68a;margin-bottom:6px;">Enter Secret PIN</h2>
  <p style="color:#94a3b8;font-size:0.9rem;">Locked exclusively for <strong id="lockNames"></strong></p>
  <input id="pinInput" type="password" inputmode="numeric" maxlength="10" placeholder="••••" autocomplete="off" />
  <button onclick="unlockGift()">Unlock Surprise</button>
  <p id="pinErr" style="color:#f87171;margin-top:10px;font-size:0.85rem;"></p>
</div>
<div class="wrap">
  <div class="badge">Private Digital Keepsake</div>
  <h1 id="occTitle"></h1>
  <div class="names" id="pairNames"></div>

  <div class="reel-stage" id="reelStage">
    <div class="reel-bars" id="reelBars"></div>
    <div class="slide-count" id="slideCount"></div>
    <div id="reelSlides"></div>
    <div class="reel-controls">
      <button class="ctrl-btn" onclick="stepSlide(-1)">◀ Prev</button>
      <button class="ctrl-btn" id="playPauseBtn" onclick="togglePlay()">⏸ Pause</button>
      <button class="ctrl-btn" onclick="stepSlide(1)">Next ▶</button>
    </div>
  </div>

  <button class="grid-toggle" id="gridToggle" onclick="toggleAllPhotos()">🖼️ View All Photos</button>
  <div class="photo-grid" id="photoGrid"></div>

  <div class="envelope-box" id="envBox" onclick="openEnvelope()">
    <div class="env-icon">💌</div>
    <div class="env-hint" id="envHint">Tap to Open Your Secret Letter</div>
    <div class="secret-msg" id="secMsg"></div>
  </div>
  <a id="songBtn" class="song-link" target="_blank" rel="noopener">🎵 Play Dedicated Song</a>
</div>
<button class="music-btn" id="musicBtn" onclick="toggleMusic()">🎵 Music On</button>

<script>
const DATA = {cfg};
document.getElementById('occTitle').textContent = DATA.occasion;
document.getElementById('pairNames').textContent = DATA.names;
document.getElementById('lockNames').textContent = DATA.names;

let slideIdx = 0, slideTimer = null, isPlaying = true, totalSlides = 0;

function makeResilientImg(src, altText) {{
  const img = document.createElement('img');
  const fullSrc = src + '?v=' + (DATA.v || '1');
  img.src = fullSrc;
  img.alt = altText;
  let retries = 0;
  img.onerror = function() {{
    if (retries < 3) {{
      retries++;
      setTimeout(() => {{ img.src = src + '?retry=' + retries + '_' + Date.now(); }}, 1500 * retries);
    }}
  }};
  return img;
}}

function showSlide(n) {{
  const slides = document.querySelectorAll('.reel-slide');
  const bars = document.querySelectorAll('.reel-bar');
  if (!slides.length) return;
  slideIdx = (n + slides.length) % slides.length;
  slides.forEach((s, i) => s.classList.toggle('active', i === slideIdx));
  bars.forEach((b, i) => b.classList.toggle('done', i <= slideIdx));
  document.getElementById('slideCount').textContent = (slideIdx + 1) + ' / ' + slides.length;
}}

function stepSlide(dir) {{ showSlide(slideIdx + dir); if (isPlaying) restartTimer(); }}
function restartTimer() {{ if (slideTimer) clearInterval(slideTimer); if (totalSlides > 1) slideTimer = setInterval(() => showSlide(slideIdx + 1), 3600); }}
function togglePlay() {{
  isPlaying = !isPlaying;
  document.getElementById('playPauseBtn').textContent = isPlaying ? '⏸ Pause' : '▶ Play';
  if (isPlaying) restartTimer(); else if (slideTimer) clearInterval(slideTimer);
}}
function toggleAllPhotos() {{
  const g = document.getElementById('photoGrid');
  g.classList.toggle('open');
  document.getElementById('gridToggle').textContent = g.classList.contains('open') ? '🔼 Hide Photo Grid' : '🖼️ View All Photos';
}}

function renderSecret(payload) {{
  document.getElementById('secMsg').textContent = payload.message || '';
  if (payload.song && payload.song.startsWith('http')) {{
    const sb = document.getElementById('songBtn'); sb.href = payload.song; sb.style.display = 'inline-block';
  }}
  const photos = (payload.photos || []).filter(Boolean);
  totalSlides = photos.length;
  if (totalSlides > 0) {{
    const stage = document.getElementById('reelStage');
    const slidesBox = document.getElementById('reelSlides');
    const barsBox = document.getElementById('reelBars');
    const gridBox = document.getElementById('photoGrid');
    slidesBox.innerHTML = ''; barsBox.innerHTML = ''; gridBox.innerHTML = '';

    photos.forEach((src, i) => {{
      const d = document.createElement('div');
      d.className = 'reel-slide' + (i === 0 ? ' active' : '');
      d.appendChild(makeResilientImg(src, 'Memory ' + (i + 1)));
      slidesBox.appendChild(d);

      const b = document.createElement('div');
      b.className = 'reel-bar' + (i === 0 ? ' done' : '');
      barsBox.appendChild(b);

      gridBox.appendChild(makeResilientImg(src, 'Photo ' + (i + 1)));
    }});
    document.getElementById('slideCount').textContent = '1 / ' + totalSlides;
    stage.style.display = 'block';
    document.getElementById('gridToggle').style.display = 'inline-block';
    restartTimer();
  }}
}}

if (DATA.expires_ts && (Date.now() / 1000) > DATA.expires_ts) document.getElementById('expiredOverlay').style.display = 'flex';
else if (DATA.encrypted) document.getElementById('pinOverlay').style.display = 'flex';
else if (DATA.payload) renderSecret(DATA.payload);

function b64ToBuf(b64) {{ const bin = atob(b64), arr = new Uint8Array(bin.length); for (let i = 0; i < bin.length; i++) arr[i] = bin.charCodeAt(i); return arr; }}
async function unlockGift() {{
  const pin = document.getElementById('pinInput').value.trim(), errEl = document.getElementById('pinErr');
  if (!pin) {{ errEl.textContent = 'Please enter PIN'; return; }}
  try {{
    const baseKey = await window.crypto.subtle.importKey('raw', new TextEncoder().encode(pin), 'PBKDF2', false, ['deriveKey']);
    const aesKey = await window.crypto.subtle.deriveKey({{ name: 'PBKDF2', salt: b64ToBuf(DATA.salt), iterations: 100000, hash: 'SHA-256' }}, baseKey, {{ name: 'AES-GCM', length: 256 }}, false, ['decrypt']);
    const plainBuf = await window.crypto.subtle.decrypt({{ name: 'AES-GCM', iv: b64ToBuf(DATA.iv) }}, aesKey, b64ToBuf(DATA.ct));
    renderSecret(JSON.parse(new TextDecoder().decode(plainBuf)));
    document.getElementById('pinOverlay').style.display = 'none';
    startMelody();
  }} catch (e) {{ errEl.textContent = 'Incorrect PIN — try again!'; }}
}}

function openEnvelope() {{
  const box = document.getElementById('envBox');
  if (!box.classList.contains('open')) {{ box.classList.add('open'); document.getElementById('envHint').textContent = '✨ Special Message Unlocked ✨'; startMelody(); }}
}}

let audioCtx = null, melodyTimer = null, musicPlaying = false, noteStep = 0;
const MELODY = [523.25, 659.25, 783.99, 659.25, 587.33, 698.46, 880.00, 698.46, 523.25, 659.25, 783.99, 1046.50];
function playNote(freq) {{
  if (!audioCtx) return;
  const osc = audioCtx.createOscillator(), gain = audioCtx.createGain();
  osc.type = 'sine'; osc.frequency.value = freq;
  gain.gain.setValueAtTime(0.055, audioCtx.currentTime);
  gain.gain.exponentialRampToValueAtTime(0.0001, audioCtx.currentTime + 1.1);
  osc.connect(gain); gain.connect(audioCtx.destination); osc.start(); osc.stop(audioCtx.currentTime + 1.15);
}}
function startMelody() {{
  if (musicPlaying) return;
  try {{
    audioCtx = audioCtx || new (window.AudioContext || window.webkitAudioContext)();
    if (audioCtx.state === 'suspended') audioCtx.resume();
    musicPlaying = true; document.getElementById('musicBtn').textContent = '🔊 Mute';
    playNote(MELODY[noteStep++ % MELODY.length]);
    melodyTimer = setInterval(() => {{ if (musicPlaying) playNote(MELODY[noteStep++ % MELODY.length]); }}, 520);
  }} catch (e) {{}}
}}
function toggleMusic() {{
  if (!musicPlaying) startMelody();
  else {{ musicPlaying = false; if (melodyTimer) clearInterval(melodyTimer); document.getElementById('musicBtn').textContent = '🎵 Music On'; }}
}}

const c = document.getElementById('fw'), ctx = c.getContext('2d');
let W, H, parts = [];
function resize() {{ W = c.width = window.innerWidth; H = c.height = window.innerHeight; }}
window.addEventListener('resize', resize); resize();
function burst() {{
  const x = Math.random() * W * 0.8 + W * 0.1, y = Math.random() * H * 0.45 + H * 0.08;
  const colors = ['#fbbf24', '#38bdf8', '#f472b6', '#a78bfa', '#34d399'];
  const col = colors[Math.floor(Math.random() * colors.length)];
  for (let i = 0; i < 34; i++) {{
    const ang = (Math.PI * 2 * i) / 34, spd = Math.random() * 3.2 + 1.2;
    parts.push({{ x, y, vx: Math.cos(ang)*spd, vy: Math.sin(ang)*spd, a: 1, col }});
  }}
}}
setInterval(burst, 1300); burst();
function loop() {{
  ctx.fillStyle = 'rgba(7, 11, 20, 0.22)'; ctx.fillRect(0, 0, W, H);
  parts.forEach((p, idx) => {{
    p.x += p.vx; p.y += p.vy; p.vy += 0.03; p.a -= 0.015;
    ctx.globalAlpha = Math.max(0, p.a); ctx.fillStyle = p.col;
    ctx.beginPath(); ctx.arc(p.x, p.y, 2.2, 0, Math.PI * 2); ctx.fill();
    if (p.a <= 0) parts.splice(idx, 1);
  }});
  ctx.globalAlpha = 1; requestAnimationFrame(loop);
}}
loop();
</script>
</body>
</html>"""


def make_luxury_qr_card(live_url, names, occasion, has_pin, out_png):
    W, H = 900, 1350
    card = Image.new("RGB", (W, H), "#0b1120")
    draw = ImageDraw.Draw(card)
    draw.rectangle([28, 28, W - 28, H - 28], outline="#fbbf24", width=5)
    draw.rectangle([44, 44, W - 44, H - 44], outline="#92400e", width=2)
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

    draw_centered(110, "A SECRET DIGITAL GIFT", f_sm, "#fbbf24")
    draw_centered(175, occasion.upper()[:30], f_title, "#ffffff")
    draw_centered(250, f"For: {names[:32]}", f_sub, "#fde68a")

    qr = qrcode.QRCode(version=2, error_correction=qrcode.constants.ERROR_CORRECT_H, box_size=14, border=2)
    qr.add_data(live_url)
    qr.make(fit=True)
    qr_img = qr.make_image(fill_color="#0b1120", back_color="#ffffff").convert("RGB").resize((520, 520))

    qx, qy = (W - 520) // 2, 360
    draw.rectangle([qx - 22, qy - 22, qx + 542, qy + 542], fill="#ffffff", outline="#fbbf24", width=8)
    card.paste(qr_img, (qx, qy))

    draw_centered(960, "Scan with Phone Camera to Open", f_sub, "#f8fafc")
    if has_pin:
        draw_centered(1030, "Protected with Private Secret PIN", f_sub, "#fbbf24")
    else:
        draw_centered(1030, "Tap Envelope Inside for Secret Note", f_sm, "#94a3b8")

    draw_centered(1220, "Crafted with Love • Private Keepsake Edition", f_sm, "#64748b")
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
                "⚠️ **Koi photo attach nahi hui!** Meharbani kar ke tasveerein aur message ek hi message mein ikhatta bhej dein."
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

        sec_note = f"AES-256 Encrypted (Secret PIN: `{pin_code}` — card par hidden hai)" if pin_code else "Open Link (No PIN)"
        caption = (
            f"🎁 **CUSTOM QR CODE GIFT READY!**\n"
            f"• **For:** `{names}` | **Occasion:** `{occasion}`\n"
            f"• **Photos Included:** `{len(photo_files)}` (Reel + All-Photos Grid) | **Privacy:** `{sec_note}`\n"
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
