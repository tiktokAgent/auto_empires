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
    message = ""

    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    unmatched = []
    for ln in lines:
        low = ln.lower()
        if low.startswith(("names:", "name:", "couple:")):
            names = ln.split(":", 1)[1].strip()
        elif low.startswith(("occasion:", "title:", "event:")):
            occasion = ln.split(":", 1)[1].strip()
        elif low.startswith(("pin:", "code:", "password:")):
            pin_code = re.sub(r"[^0-9A-Za-z]", "", ln.split(":", 1)[1].strip())[:8]
        elif low.startswith(("message:", "msg:", "note:", "letter:")):
            message = ln.split(":", 1)[1].strip()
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

    return names.strip(), occasion.strip(), pin_code.strip(), message.strip()


def download_and_optimize_photos(attachments, gift_dir):
    saved_files = []
    for att in (attachments or [])[:10]:
        ctype = (att.get("content_type") or "").lower()
        fname = (att.get("filename") or "").lower()
        url = att.get("url") or ""
        if not url:
            continue
        if "image" not in ctype and not fname.endswith((".jpg", ".jpeg", ".png", ".webp")):
            continue
        try:
            r = requests.get(url, timeout=30)
            if r.status_code == 200 and len(r.content) > 1000:
                img = Image.open(BytesIO(r.content)).convert("RGB")
                img.thumbnail((1200, 1600), Image.Resampling.LANCZOS)
                rand_name = f"img_{secrets.token_hex(8)}.jpg"
                out_path = os.path.join(gift_dir, rand_name)
                img.save(out_path, format="JPEG", quality=84, optimize=True)
                saved_files.append(rand_name)
        except Exception as e:
            print("Image download skip:", e)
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


def build_gift_html(names, occasion, message, pin_code, photo_files, expires_ts):
    secret_obj = {"message": message, "photos": photo_files}
    if pin_code:
        sec_block = encrypt_secret_payload(secret_obj, pin_code)
    else:
        sec_block = {"encrypted": False, "payload": secret_obj}

    cfg = json.dumps({
        "names": names,
        "occasion": occasion,
        "expires_ts": expires_ts,
        **sec_block,
    })

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0" />
<meta name="robots" content="noindex, nofollow, noarchive" />
<title>{occasion} — {names}</title>
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{
    font-family: 'Segoe UI', system-ui, -apple-system, sans-serif;
    background: radial-gradient(circle at top, #17203a 0%, #070b14 75%);
    color: #f8fafc; min-height: 100vh; overflow-x: hidden; text-align: center;
  }}
  canvas#fw {{ position: fixed; inset: 0; width: 100%; height: 100%; pointer-events: none; z-index: 1; }}
  .wrap {{ position: relative; z-index: 2; max-width: 480px; margin: 0 auto; padding: 28px 18px 70px; }}
  .badge {{
    display: inline-block; padding: 6px 16px; border-radius: 999px;
    background: rgba(251, 191, 36, 0.14); border: 1px solid rgba(251, 191, 36, 0.45);
    color: #fbbf24; font-size: 12px; letter-spacing: 2px; text-transform: uppercase; margin-bottom: 14px;
  }}
  h1 {{
    font-size: 2.05rem; line-height: 1.2;
    background: linear-gradient(135deg, #fde68a, #f59e0b, #fef3c7);
    -webkit-background-clip: text; -webkit-text-fill-color: transparent; margin-bottom: 8px;
  }}
  .names {{ font-size: 1.25rem; color: #e2e8f0; font-weight: 600; margin-bottom: 24px; }}
  .envelope-box {{
    background: linear-gradient(145deg, rgba(30,41,59,0.88), rgba(15,23,42,0.96));
    border: 1.5px solid rgba(251, 191, 36, 0.45);
    border-radius: 20px; padding: 24px 20px; margin-bottom: 24px;
    box-shadow: 0 15px 35px rgba(0,0,0,0.45); cursor: pointer; transition: transform 0.25s ease;
  }}
  .envelope-box:active {{ transform: scale(0.98); }}
  .env-icon {{ font-size: 44px; margin-bottom: 10px; }}
  .env-hint {{ color: #fbbf24; font-weight: 600; font-size: 0.95rem; }}
  .secret-msg {{
    display: none; margin-top: 16px; padding-top: 16px;
    border-top: 1px dashed rgba(251,191,36,0.35);
    font-size: 1.05rem; line-height: 1.65; color: #f1f5f9; white-space: pre-line;
  }}
  .envelope-box.open .secret-msg {{ display: block; animation: fadeIn 0.6s ease; }}
  .gallery {{ display: grid; grid-template-columns: 1fr; gap: 16px; margin-top: 18px; }}
  .photo-card {{
    background: rgba(30,41,59,0.72); border: 1px solid rgba(251,191,36,0.3);
    border-radius: 18px; padding: 10px; box-shadow: 0 10px 25px rgba(0,0,0,0.4);
  }}
  .photo-card img {{ width: 100%; border-radius: 12px; display: block; object-fit: cover; max-height: 460px; }}
  .music-btn {{
    position: fixed; bottom: 18px; right: 18px; z-index: 10;
    background: #fbbf24; color: #0f172a; border: none; border-radius: 999px;
    padding: 10px 16px; font-weight: 700; font-size: 13px; cursor: pointer;
    box-shadow: 0 6px 20px rgba(251,191,36,0.4);
  }}
  .overlay {{
    position: fixed; inset: 0; z-index: 50; background: rgba(7, 11, 20, 0.98);
    display: none; flex-direction: column; align-items: center; justify-content: center; padding: 24px;
  }}
  .overlay input {{
    width: 190px; text-align: center; font-size: 1.5rem; letter-spacing: 6px;
    padding: 12px; border-radius: 14px; border: 2px solid #fbbf24;
    background: #1e293b; color: #fff; margin: 16px 0;
  }}
  .overlay button {{
    background: linear-gradient(135deg, #fbbf24, #d97706);
    color: #0f172a; font-weight: 700; border: none; border-radius: 12px;
    padding: 12px 28px; font-size: 1rem; cursor: pointer;
  }}
  @keyframes fadeIn {{ from {{ opacity: 0; transform: translateY(8px); }} to {{ opacity: 1; transform: translateY(0); }} }}
</style>
</head>
<body>
<canvas id="fw"></canvas>

<div id="expiredOverlay" class="overlay">
  <div class="badge">Privacy Protection</div>
  <h2 style="color:#fde68a;margin-bottom:8px;">This Keepsake Has Expired</h2>
  <p style="color:#94a3b8;max-width:340px;line-height:1.5;">For client privacy, temporary memory pages are automatically closed after {EXPIRY_DAYS} days.</p>
</div>

<div id="pinOverlay" class="overlay">
  <div class="badge">AES-256 Encrypted Gift</div>
  <h2 style="color:#fde68a;margin-bottom:6px;">Enter Secret PIN</h2>
  <p style="color:#94a3b8;font-size:0.9rem;">Locked exclusively for <strong id="lockNames"></strong></p>
  <input id="pinInput" type="password" inputmode="numeric" maxlength="8" placeholder="••••" />
  <button onclick="unlockGift()">Unlock Surprise</button>
  <p id="pinErr" style="color:#f87171;margin-top:10px;font-size:0.85rem;"></p>
</div>

<div class="wrap">
  <div class="badge">Private Digital Keepsake</div>
  <h1 id="occTitle"></h1>
  <div class="names" id="pairNames"></div>

  <div class="envelope-box" id="envBox" onclick="openEnvelope()">
    <div class="env-icon">💌</div>
    <div class="env-hint" id="envHint">Tap to Open Your Secret Letter</div>
    <div class="secret-msg" id="secMsg"></div>
  </div>

  <div class="gallery" id="photoGallery"></div>
</div>

<button class="music-btn" onclick="playChime()">✨ Play Chime</button>

<script>
const DATA = {cfg};
document.getElementById('occTitle').textContent = DATA.occasion;
document.getElementById('pairNames').textContent = DATA.names;
document.getElementById('lockNames').textContent = DATA.names;

function renderSecret(payload) {{
  document.getElementById('secMsg').textContent = payload.message || '';
  const gal = document.getElementById('photoGallery');
  gal.innerHTML = '';
  (payload.photos || []).forEach((src, i) => {{
    if (!src) return;
    const card = document.createElement('div');
    card.className = 'photo-card';
    const img = document.createElement('img');
    img.src = src;
    img.alt = 'Memory ' + (i + 1);
    card.appendChild(img);
    gal.appendChild(card);
  }});
}}

if (DATA.expires_ts && (Date.now() / 1000) > DATA.expires_ts) {{
  document.getElementById('expiredOverlay').style.display = 'flex';
}} else if (DATA.encrypted) {{
  document.getElementById('pinOverlay').style.display = 'flex';
}} else if (DATA.payload) {{
  renderSecret(DATA.payload);
}}

function b64ToBuf(b64) {{
  const bin = atob(b64);
  const arr = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) arr[i] = bin.charCodeAt(i);
  return arr;
}}

async function unlockGift() {{
  const pin = document.getElementById('pinInput').value.trim();
  const errEl = document.getElementById('pinErr');
  if (!pin) {{ errEl.textContent = 'Please enter PIN'; return; }}
  try {{
    const baseKey = await window.crypto.subtle.importKey(
      'raw', new TextEncoder().encode(pin), 'PBKDF2', false, ['deriveKey']
    );
    const aesKey = await window.crypto.subtle.deriveKey(
      {{ name: 'PBKDF2', salt: b64ToBuf(DATA.salt), iterations: 100000, hash: 'SHA-256' }},
      baseKey, {{ name: 'AES-GCM', length: 256 }}, false, ['decrypt']
    );
    const plainBuf = await window.crypto.subtle.decrypt(
      {{ name: 'AES-GCM', iv: b64ToBuf(DATA.iv) }}, aesKey, b64ToBuf(DATA.ct)
    );
    const payload = JSON.parse(new TextDecoder().decode(plainBuf));
    renderSecret(payload);
    document.getElementById('pinOverlay').style.display = 'none';
    playChime();
  }} catch (e) {{
    errEl.textContent = 'Incorrect PIN — try again!';
  }}
}}

function openEnvelope() {{
  const box = document.getElementById('envBox');
  if (!box.classList.contains('open')) {{
    box.classList.add('open');
    document.getElementById('envHint').textContent = '✨ Special Message Unlocked ✨';
    playChime();
  }}
}}

function playChime() {{
  try {{
    const ctx = new (window.AudioContext || window.webkitAudioContext)();
    const notes = [523.25, 659.25, 783.99, 1046.5];
    notes.forEach((freq, idx) => {{
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = 'sine'; osc.frequency.value = freq;
      gain.gain.setValueAtTime(0.08, ctx.currentTime + idx * 0.18);
      gain.gain.exponentialRampToValueAtTime(0.0001, ctx.currentTime + idx * 0.18 + 0.9);
      osc.connect(gain); gain.connect(ctx.destination);
      osc.start(ctx.currentTime + idx * 0.18);
      osc.stop(ctx.currentTime + idx * 0.18 + 0.95);
    }});
  }} catch (e) {{}}
}}

const c = document.getElementById('fw'), ctx = c.getContext('2d');
let W, H, parts = [];
function resize() {{ W = c.width = window.innerWidth; H = c.height = window.innerHeight; }}
window.addEventListener('resize', resize); resize();
function burst() {{
  const x = Math.random() * W * 0.8 + W * 0.1;
  const y = Math.random() * H * 0.45 + H * 0.08;
  const colors = ['#fbbf24', '#38bdf8', '#f472b6', '#a78bfa', '#34d399'];
  const col = colors[Math.floor(Math.random() * colors.length)];
  for (let i = 0; i < 34; i++) {{
    const ang = (Math.PI * 2 * i) / 34;
    const spd = Math.random() * 3.2 + 1.2;
    parts.push({{ x, y, vx: Math.cos(ang)*spd, vy: Math.sin(ang)*spd, a: 1, col }});
  }}
}}
setInterval(burst, 1300); burst();
function loop() {{
  ctx.fillStyle = 'rgba(7, 11, 20, 0.22)';
  ctx.fillRect(0, 0, W, H);
  parts.forEach((p, idx) => {{
    p.x += p.vx; p.y += p.vy; p.vy += 0.03; p.a -= 0.015;
    ctx.globalAlpha = Math.max(0, p.a);
    ctx.fillStyle = p.col;
    ctx.beginPath(); ctx.arc(p.x, p.y, 2.2, 0, Math.PI * 2); ctx.fill();
    if (p.a <= 0) parts.splice(idx, 1);
  }});
  ctx.globalAlpha = 1;
  requestAnimationFrame(loop);
}}
loop();
</script>
</body>
</html>"""


def make_luxury_qr_card(live_url, names, occasion, pin_code, out_png):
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
    if pin_code:
        draw_centered(1030, f"Secret Unlock PIN: {pin_code}", f_sub, "#fbbf24")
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


def send_card_to_discord(token, channel_id, reply_to_id, card_png, caption):
    url = f"https://discord.com/api/v10/channels/{channel_id}/messages"
    payload = {
        "content": caption,
        "message_reference": {"message_id": reply_to_id},
    }
    with open(card_png, "rb") as fh:
        r = requests.post(
            url,
            headers=discord_headers(token),
            data={"payload_json": json.dumps(payload)},
            files={"files[0]": (os.path.basename(card_png), fh, "image/png")},
            timeout=45,
        )
    if r.status_code not in (200, 201):
        print("Discord Bot reply warning:", r.status_code, r.text[:250])


def main():
    token = os.getenv("DISCORD_BOT_TOKEN", "").strip()
    channel_id = os.getenv("QR_ORDERS_CHANNEL_ID", "").strip()
    if not token or not channel_id:
        raise RuntimeError("DISCORD_BOT_TOKEN ya QR_ORDERS_CHANNEL_ID secret missing hai.")

    now_ts = int(time.time())
    expires_ts = now_ts + EXPIRY_DAYS * 86400
    cleanup_expired_gifts(now_ts)

    gh_repo = (os.getenv("GITHUB_REPOSITORY") or "").strip()
    if "/" in gh_repo:
        owner, repo = gh_repo.split("/", 1)
    else:
        owner, repo = "tiktokAgent", "auto_empires"

    r = requests.get(
        f"https://discord.com/api/v10/channels/{channel_id}/messages?limit=20",
        headers=discord_headers(token),
        timeout=25,
    )
    if r.status_code != 200:
        raise RuntimeError(f"Discord messages read error {r.status_code}: {r.text[:200]}")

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

        names, occasion, pin_code, message = parse_order_text(content)
        if not names:
            names = "Someone Special"

        slug = slugify(names)
        gift_dir = os.path.join("gifts", slug)
        os.makedirs(gift_dir, exist_ok=True)

        photo_files = download_and_optimize_photos(attachments, gift_dir)
        html_code = build_gift_html(names, occasion, message, pin_code, photo_files, expires_ts)

        with open(os.path.join(gift_dir, "index.html"), "w", encoding="utf-8") as f:
            f.write(html_code)
        with open(os.path.join(gift_dir, "meta.json"), "w", encoding="utf-8") as f:
            json.dump({"names": names, "occasion": occasion, "created_ts": now_ts, "expires_ts": expires_ts}, f)

        live_url = f"https://{owner.lower()}.github.io/{repo}/gifts/{slug}/"
        card_png = f"QR_Gift_{slug}.png"
        make_luxury_qr_card(live_url, names, occasion, pin_code, card_png)

        sec_note = f"AES-256 Encrypted (`PIN: {pin_code}`)" if pin_code else "Open Link (No PIN)"
        caption = (
            f"🎁 **CUSTOM QR CODE GIFT READY!**\n"
            f"• **For:** `{names}` | **Occasion:** `{occasion}`\n"
            f"• **Photos Included:** `{len(photo_files)}` | **Privacy:** `{sec_note}` *(Auto-expires in {EXPIRY_DAYS} days)*\n"
            f"• **Live Link (30s mein active hoga):** {live_url}\n"
            f"*(Neeche wala Luxury QR Gift Card save kar ke client ko WhatsApp kar dein!)*"
        )
        send_card_to_discord(token, channel_id, mid, card_png, caption)
        react_done(token, channel_id, mid)

        processed.append(mid)
        made_count += 1
        time.sleep(1.0)

    save_processed(processed)
    print(f"Done. New QR gifts created: {made_count}")


if __name__ == "__main__":
    main()
