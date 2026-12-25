import os
import re
import json
import time
import copy
import wave
import base64
import shutil
import asyncio
import subprocess
import requests
from datetime import datetime, timezone, timedelta
from groq import Groq

try:
    import edge_tts
    HAS_EDGE_TTS = True
except Exception:
    HAS_EDGE_TTS = False

PKT = timezone(timedelta(hours=5))
HISTORY_FILE = "content_history.json"

# ================== AI & VOICE SETTINGS ==================
# Text/Script order: pehle Gemini (saaf Urdu ke liye), fail ho to Groq backup.
# Agar Groq pehle rakhna ho to ["groq", "gemini"] kar dein.
AI_PROVIDER_ORDER = ["gemini", "groq"]

# Main awaz: Gemini TTS (insani awaz). Awaz badalni ho to sirf naam badlein.
# Mard: Charon, Algieba, Enceladus, Iapetus | Aurat: Sulafat, Vindemiatrix, Despina, Achernar
GEMINI_TTS_MODELS = ["gemini-3.8-flash-tts", "gemini-3.8-flash-lite-tts"]
ISLAMIC_VOICE = "Charon"
STORY_VOICE = "Sulafat"

ISLAMIC_STYLE = (
    "calm, warm, respectful documentary narrator; unhurried natural pace, "
    "gentle pauses, quiet wonder, building suspense softly"
)
STORY_STYLE = (
    "soft, intimate, heartfelt storyteller; slow natural pace, "
    "real emotion, gentle pauses, never theatrical"
)

# Backup awaz (sirf tab jab Gemini fail ho)
EDGE_EN_VOICE = "en-US-AndrewMultilingualNeural"
EDGE_UR_VOICE = "ur-PK-AsadNeural"

WRITING_RULE = """

NATURAL SPEECH RULE FOR BOTH VOICEOVERS:
- Write the way a real person tells a story aloud: short sentences, simple words.
- Use commas, full stops and '...' where the narrator should pause or breathe.
- NO scene numbers, NO stage directions, NO brackets, NO emojis inside voiceover text.
"""

NON_CHAT = ("whisper", "tts", "guard", "embed", "moderation", "speech", "audio", "transcrib", "orpheus", "playai")
PREFERRED = [
    "llama-3.3-70b-versatile",
    "openai/gpt-oss-120b",
    "meta-llama/llama-4-maverick-17b-128e-instruct",
    "openai/gpt-oss-20b",
    "qwen/qwen3-32b",
    "llama-3.1-8b-instant",
]


def get_webhook(channel_type=""):
    names = []
    if channel_type == "islamic":
        names.append("ISLAMIC_WEBHOOK")
    if channel_type == "story":
        names.append("STORY_WEBHOOK")
    names += ["CONTENT_WEBHOOK", "DISCORD_WEBHOOK", "DISCORD_WEBHOOK_URL"]
    for key in names:
        val = (os.getenv(key) or "").strip()
        if val:
            return val
    raise RuntimeError("CONTENT_WEBHOOK / DISCORD_WEBHOOK / DISCORD_WEBHOOK_URL secret missing hai!")


def has_urdu_script(text):
    return len(re.findall(r"[\u0600-\u06FF]", text or "")) > 50


def clean_prompt(text):
    t = (text or "").strip()
    t = re.sub(r"^```(?:text)?\s*|\s*```$", "", t, flags=re.IGNORECASE).strip()
    t = re.sub(
        r"^(?:\*\*|#|\s)*(?:image\s*prompt|motion\s*prompt|scene\s*\d+|shot\s*\d+|prompt\s*\d+)\s*[:\-–]\s*(?:\*\*)?\s*",
        "",
        t,
        flags=re.IGNORECASE,
    ).strip()
    if len(t) >= 2 and ((t[0] == '"' and t[-1] == '"') or (t[0] == "`" and t[-1] == "`")):
        t = t[1:-1].strip()
    return t


def split_chunks(text, limit=1850):
    chunks, cur = [], ""
    for line in (text or "").split("\n"):
        while len(line) > limit:
            if cur.strip():
                chunks.append(cur.strip())
            cur = ""
            cut = line.rfind(" ", 0, limit)
            cut = cut if cut > 0 else limit
            chunks.append(line[:cut].strip())
            line = line[cut:].strip()
        if len(cur) + len(line) + 1 > limit:
            if cur.strip():
                chunks.append(cur.strip())
            cur = line + "\n"
        else:
            cur += line + "\n"
    if cur.strip():
        chunks.append(cur.strip())
    return chunks


def _retry_wait(response, default=3.0):
    try:
        return min(float(response.json().get("retry_after", default)), 30.0) + 0.5
    except Exception:
        return default


def send_single_msg(url, content, retries=5):
    msg = (content or "").strip()
    if not msg:
        return
    for ch in split_chunks(msg, limit=1900):
        sent = False
        last = ""
        for _ in range(retries):
            try:
                r = requests.post(url, json={"content": ch}, timeout=25)
            except requests.RequestException as e:
                last = str(e)[:150]
                time.sleep(3)
                continue
            if r.status_code in (200, 204):
                sent = True
                break
            last = f"{r.status_code} {r.text[:150]}"
            if r.status_code == 429:
                time.sleep(_retry_wait(r))
            elif r.status_code >= 500:
                time.sleep(3)
            else:
                break
        if not sent:
            # webhook URL error message mein na aaye
            raise RuntimeError("Discord message nahi gaya: " + last.replace(url, "***"))
        time.sleep(1.05)


def send_files(url, files_list, label="Voiceover & Subtitles"):
    valid = [p for p in (files_list or []) if p and os.path.exists(p) and os.path.getsize(p) > 0]
    if not valid:
        send_single_msg(url, f"⚠️ {label} — audio nahi ban saki, logs check karein.")
        return
    mimes = {".mp3": "audio/mpeg", ".wav": "audio/wav", ".srt": "text/plain; charset=utf-8"}
    opened = []
    try:
        multipart = {}
        for idx, fpath in enumerate(valid):
            fh = open(fpath, "rb")
            opened.append(fh)
            mime = mimes.get(os.path.splitext(fpath)[1].lower(), "application/octet-stream")
            multipart[f"files[{idx}]"] = (os.path.basename(fpath), fh, mime)
        last = ""
        for _ in range(3):
            for fh in opened:
                fh.seek(0)
            try:
                r = requests.post(url, data={"content": label}, files=multipart, timeout=90)
            except requests.RequestException as e:
                last = str(e)[:150]
                time.sleep(3)
                continue
            if r.status_code in (200, 204):
                time.sleep(1.0)
                return
            last = f"{r.status_code} {r.text[:150]}"
            time.sleep(_retry_wait(r))
        raise RuntimeError("Discord file upload fail: " + last.replace(url, "***"))
    finally:
        for fh in opened:
            fh.close()


def send_package_separately(channel_type, header_text, en_text, ur_text, scenes,
                            en_files, ur_files, en_label, ur_label):
    url = get_webhook(channel_type)
    send_single_msg(url, header_text)

    vo_en = clean_prompt(en_text)
    if vo_en:
        send_single_msg(url, "🇬🇧 **English Voiceover Script ↓ (sirf script hai, seedha copy karein):**")
        send_single_msg(url, vo_en)

    vo_ur = clean_prompt(ur_text)
    if vo_ur:
        send_single_msg(url, "🇵🇰 **Urdu Voiceover Script ↓ (sirf script hai, seedha copy karein):**")
        send_single_msg(url, vo_ur)

    for idx, sc in enumerate(scenes or [], 1):
        sec = sc.get("sec", "")
        img_p = clean_prompt(sc.get("image_prompt", ""))
        mot_p = clean_prompt(sc.get("motion_prompt", ""))
        if img_p:
            send_single_msg(url, f"**━━ Scene {idx} ({sec}) — 🖼️ Image Prompt ↓ ━━**")
            send_single_msg(url, img_p)
        if mot_p:
            send_single_msg(url, f"**━━ Scene {idx} ({sec}) — 🎥 Motion Prompt ↓ ━━**")
            send_single_msg(url, mot_p)

    send_files(url, en_files, en_label)
    send_files(url, ur_files, ur_label)


def load_history():
    data = {}
    if os.path.exists(HISTORY_FILE):
        try:
            with open(HISTORY_FILE, "r", encoding="utf-8") as f:
                loaded = json.load(f)
                if isinstance(loaded, dict):
                    data = loaded
        except Exception as e:
            print("History load warning:", e)
    data.setdefault("islamic_topics", [])
    data.setdefault("story_titles", [])
    data.setdefault("pending_islamic_part2", None)
    data.setdefault("run_count", 0)
    return data


def save_history(data):
    data["islamic_topics"] = data.get("islamic_topics", [])[-80:]
    data["story_titles"] = data.get("story_titles", [])[-80:]
    tmp = HISTORY_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp, HISTORY_FILE)


def parse_json_obj(raw):
    raw = re.sub(r"<think>.*?</think>", "", raw or "", flags=re.DOTALL | re.IGNORECASE).strip()
    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.IGNORECASE).strip()
    start, end = raw.find("{"), raw.rfind("}")
    if start != -1 and end > start:
        blob = raw[start:end + 1]
        try:
            return json.loads(blob, strict=False)
        except json.JSONDecodeError:
            cleaned = re.sub(r",\s*([}\]])", r"\1", blob)
            return json.loads(cleaned, strict=False)
    raise ValueError("Valid JSON not found")


def check_package(parsed, required_keys, min_scenes):
    missing = [k for k in (required_keys or ()) if not parsed.get(k)]
    if missing:
        raise ValueError(f"Missing keys: {missing}")
    scenes = parsed.get("scenes")
    if min_scenes and (not isinstance(scenes, list) or len(scenes) < min_scenes
                       or not all(isinstance(s, dict) for s in scenes)):
        raise ValueError("Scenes poore nahi aaye")
    return parsed


def discover_gemini_models(key):
    preferred = ["gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash-lite", "gemini-2.5-flash"]
    try:
        r = requests.get(
            "https://generativelanguage.googleapis.com/v1beta/models?pageSize=200",
            headers={"x-goog-api-key": key},
            timeout=15,
        )
        if r.status_code == 200:
            found = []
            for m in r.json().get("models", []):
                name = (m.get("name") or "").replace("models/", "")
                low = name.lower()
                if "generateContent" in (m.get("supportedGenerationMethods") or []) and "gemini" in low:
                    if not any(x in low for x in ("embedding", "tts", "image", "imagen", "veo", "audio", "live")):
                        found.append(name)
            if found:
                return ([x for x in preferred if x in found] + [x for x in found if x not in preferred])[:5]
    except Exception:
        pass
    return preferred


def discover_gemini_tts_models(key):
    try:
        r = requests.get(
            "https://generativelanguage.googleapis.com/v1beta/models?pageSize=200",
            headers={"x-goog-api-key": key},
            timeout=15,
        )
        if r.status_code == 200:
            found = []
            for m in r.json().get("models", []):
                name = (m.get("name") or "").replace("models/", "")
                low = name.lower()
                if "generateContent" in (m.get("supportedGenerationMethods") or []) and "gemini" in low and "tts" in low:
                    found.append(name)
            if found:
                ordered = [x for x in GEMINI_TTS_MODELS if x in found] + [x for x in found if x not in GEMINI_TTS_MODELS]
                return ordered[:5]
    except Exception:
        pass
    return list(GEMINI_TTS_MODELS)


def _ask_gemini(prompt, required_keys, min_scenes, errors):
    g_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not g_key:
        errors.append("Gemini: GEMINI_API_KEY missing")
        return None
    for model in discover_gemini_models(g_key):
        try:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
            body = {
                "contents": [{"parts": [{"text": "Return ONLY a single valid JSON object.\n\n" + prompt}]}],
                "generationConfig": {"maxOutputTokens": 16000, "responseMimeType": "application/json"},
            }
            r = requests.post(url, json=body, headers={"x-goog-api-key": g_key}, timeout=120)
            if r.status_code != 200:
                errors.append(f"Gemini/{model}: HTTP {r.status_code} {r.text[:80]}")
                continue
            cands = r.json().get("candidates") or []
            if not cands:
                errors.append(f"Gemini/{model}: Empty candidates")
                continue
            parts = (cands[0].get("content") or {}).get("parts") or []
            txt = "\n".join(p.get("text", "") for p in parts if not p.get("thought") and p.get("text")).strip()
            if not txt:
                errors.append(f"Gemini/{model}: Empty text")
                continue
            return check_package(parse_json_obj(txt), required_keys, min_scenes)
        except Exception as e:
            errors.append(f"Gemini/{model}: {str(e)[:90]}")
    return None


def _ask_groq(prompt, required_keys, min_scenes, errors):
    key = os.getenv("GROQ_API_KEY", "").strip()
    if not key:
        errors.append("Groq: GROQ_API_KEY missing")
        return None
    try:
        client = Groq(api_key=key, timeout=90.0)
        models = [m.id for m in client.models.list().data if getattr(m, "active", True)]
        chat = [m for m in models if not any(k in m.lower() for k in NON_CHAT)]
        ranked = [m for m in PREFERRED if m in chat] + [m for m in sorted(chat) if m not in PREFERRED]
        for m in ranked[:8]:
            # Pehle bari limit (kahani kat na jaye), na chale to choti (429 par double-hit nahi)
            for max_tokens in (8000, 5000):
                try:
                    kwargs = {
                        "model": m,
                        "temperature": 0.75,
                        "max_tokens": max_tokens,
                        "messages": [
                            {"role": "system", "content": "Return ONLY a single valid JSON object. No markdown fences, no commentary."},
                            {"role": "user", "content": prompt},
                        ],
                    }
                    try:
                        r = client.chat.completions.create(**kwargs, response_format={"type": "json_object"})
                    except Exception as rf_err:
                        err_low = str(rf_err).lower()
                        if any(x in err_low for x in ("429", "rate_limit", "rate limit", "too large")):
                            raise
                        if "response_format" in err_low or "json" in err_low:
                            r = client.chat.completions.create(**kwargs)
                        else:
                            raise
                    parsed = parse_json_obj(r.choices[0].message.content or "")
                    return check_package(parsed, required_keys, min_scenes)
                except Exception as e:
                    err_str = str(e)
                    errors.append(f"Groq/{m}: {err_str[:90]}")
                    err_low = err_str.lower()
                    if any(x in err_low for x in ("429", "rate_limit", "rate limit", "too large", "decommissioned", "not found", "model_not_found")):
                        break
    except Exception as e:
        errors.append(f"GroqList: {str(e)[:90]}")
    return None


def ask_ai_json(prompt, required_keys=None, min_scenes=0):
    errors = []
    runners = {"gemini": _ask_gemini, "groq": _ask_groq}
    for provider in AI_PROVIDER_ORDER:
        fn = runners.get(provider.lower())
        if not fn:
            continue
        res = fn(prompt, required_keys, min_scenes, errors)
        if res is not None:
            return res
    raise RuntimeError("AI keys fail ho gayin: " + " | ".join(errors[:8]))


# ================== VOICE / SUBTITLES ==================
def _srt_ts(sec):
    ms = int(round(max(0.0, sec) * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _write_srt(cues, srt_path):
    with open(srt_path, "w", encoding="utf-8") as f:
        f.write("\n".join(
            f"{i}\n{_srt_ts(a)} --> {_srt_ts(b)}\n{t}\n" for i, (a, b, t) in enumerate(cues, 1)
        ))


def _estimate_cues(text, duration, words_per_cue=4):
    """Har line ko uske harfon aur pause ke hisab se waqt deta hai (andaza)."""
    words = (text or "").split()
    groups, cur = [], []
    for w in words:
        cur.append(w)
        if len(cur) >= words_per_cue or w.endswith((".", "!", "?", "۔", "؟", "…")):
            groups.append(cur)
            cur = []
    if cur:
        groups.append(cur)
    if not groups:
        return []
    weights = []
    for g in groups:
        line = " ".join(g)
        extra = 8 if line.endswith((".", "!", "?", "۔", "؟", "…")) else 0
        weights.append(len(line) + extra)
    total = float(sum(weights))
    cues, t = [], 0.0
    for g, weight in zip(groups, weights):
        step = duration * weight / total
        cues.append((t, t + step, " ".join(g)))
        t += step
    return cues


def _wav_to_mp3(wav_path, mp3_path):
    """ffmpeg ho to awaz ka volume TikTok level par karke mp3, warna wav hi theek hai."""
    if not shutil.which("ffmpeg"):
        return wav_path
    try:
        subprocess.run(
            ["ffmpeg", "-y", "-i", wav_path, "-af", "loudnorm=I=-16:TP=-1.5:LRA=11",
             "-ar", "44100", "-b:a", "160k", mp3_path],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120,
        )
        if os.path.exists(mp3_path) and os.path.getsize(mp3_path) > 0:
            return mp3_path
        return wav_path
    except Exception as e:
        print("ffmpeg warning:", e)
        return wav_path


def _extract_audio_part(resp_json):
    for cand in (resp_json.get("candidates") or []):
        for part in ((cand.get("content") or {}).get("parts") or []):
            inline = part.get("inlineData") or part.get("inline_data")
            if inline and inline.get("data"):
                mime = (inline.get("mimeType") or inline.get("mime_type") or "").lower()
                return inline.get("data"), mime
    return None, ""


def gemini_voice(text, voice, style, prefix):
    key = os.getenv("GEMINI_API_KEY", "").strip()
    if not key:
        print("Gemini TTS skip: GEMINI_API_KEY nahi hai.")
        return []

    payloads = [
        ("primary", {
            "contents": [{"role": "user", "parts": [{"text": text, "speech_metadata": {"style": style}}]}],
            "generationConfig": {
                "responseModalities": ["AUDIO"],
                "speechConfig": {"voiceConfig": {"voice": voice}},
            },
        }),
        ("standard", {
            "contents": [{"parts": [{"text": text}]}],
            "generationConfig": {
                "responseModalities": ["AUDIO"],
                "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice}}},
            },
        }),
    ]

    models = discover_gemini_tts_models(key)
    print(f"{prefix}: TTS models try list -> {models}")

    for model in models:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        model_dead = False
        for p_name, body in payloads:
            if model_dead:
                break
            for attempt in range(2):
                try:
                    r = requests.post(url, json=body, headers={"x-goog-api-key": key}, timeout=90)
                    if r.status_code in (429, 500, 503):
                        print(f"Gemini TTS {model} ({p_name}): HTTP {r.status_code}, retry...")
                        if attempt == 0:
                            time.sleep(5)
                            continue
                        model_dead = True
                        break
                    if r.status_code == 404:
                        print(f"Gemini TTS {model}: HTTP 404 (model available nahi), next model...")
                        model_dead = True
                        break
                    if r.status_code == 400:
                        print(f"Gemini TTS {model} ({p_name}): HTTP 400 {r.text[:180]}")
                        break
                    if r.status_code != 200:
                        print(f"Gemini TTS {model} ({p_name}): HTTP {r.status_code} {r.text[:180]}")
                        model_dead = True
                        break

                    b64_data, mime_type = _extract_audio_part(r.json())
                    if not b64_data:
                        print(f"Gemini TTS {model} ({p_name}): audio data empty tha.")
                        break

                    audio = base64.b64decode(b64_data)
                    srt_path = f"{prefix}_captions.srt"

                    if "mpeg" in mime_type or "mp3" in mime_type:
                        mp3_path = f"{prefix}_voice.mp3"
                        if len(audio) < 10_000:
                            print(f"Gemini TTS {model}: mp3 bohat choti ({len(audio)} bytes), retry...")
                            continue
                        with open(mp3_path, "wb") as f:
                            f.write(audio)
                        est_dur = max(25.0, len(text.split()) / 2.3)
                        _write_srt(_estimate_cues(text, est_dur), srt_path)
                        print(f"{prefix}: {model} ({p_name}) / {voice} -> MP3 ({len(audio)} bytes)")
                        return [mp3_path, srt_path]

                    wav_path = f"{prefix}_voice.wav"
                    is_wav = len(audio) >= 12 and audio[:4] == b"RIFF" and audio[8:12] == b"WAVE"
                    if is_wav:
                        with open(wav_path, "wb") as f:
                            f.write(audio)
                    else:
                        if len(audio) % 2 != 0:
                            audio = audio[:-1]
                        m_rate = re.search(r"rate=(\d+)", mime_type)
                        sample_rate = int(m_rate.group(1)) if m_rate else 24000
                        with wave.open(wav_path, "wb") as w:
                            w.setnchannels(1)
                            w.setsampwidth(2)
                            w.setframerate(sample_rate)
                            w.writeframes(audio)

                    with wave.open(wav_path, "rb") as w:
                        duration = w.getnframes() / float(w.getframerate())
                    if duration < 20:
                        print(f"Gemini TTS {model}: awaz bohat choti ({duration:.0f}s), retry...")
                        if attempt == 0:
                            continue
                        break

                    _write_srt(_estimate_cues(text, duration), srt_path)
                    print(f"{prefix}: {model} ({p_name}) / {voice} -> {duration:.0f}s (mime: {mime_type or 'wav'})")
                    return [_wav_to_mp3(wav_path, f"{prefix}_voice.mp3"), srt_path]
                except Exception as e:
                    print(f"Gemini TTS {model} ({p_name}) warning:", str(e)[:200])
                    if attempt == 0:
                        time.sleep(3)
    return []


async def _edge_async(text, voice, mp3_path, srt_path):
    try:
        comm = edge_tts.Communicate(text, voice=voice, boundary="WordBoundary")
    except TypeError:  # purana edge-tts version
        comm = edge_tts.Communicate(text, voice=voice)
    words = []
    with open(mp3_path, "wb") as af:
        async for chunk in comm.stream():
            if chunk.get("type") == "audio":
                af.write(chunk["data"])
            elif chunk.get("type") == "WordBoundary":
                start = chunk.get("offset", 0) / 10_000_000.0
                dur = chunk.get("duration", 0) / 10_000_000.0
                words.append((start, start + max(dur, 0.2), chunk.get("text", "")))
    cues = []
    for i in range(0, len(words), 4):
        grp = words[i:i + 4]
        cues.append((grp[0][0], grp[-1][1], " ".join(x[2] for x in grp)))
    if not cues:
        cues = _estimate_cues(text, max(60.0, len(text.split()) / 2.2))
    _write_srt(cues, srt_path)


def edge_voice(text, voice, prefix):
    if not HAS_EDGE_TTS:
        print("edge-tts library installed nahi hai.")
        return []
    mp3_path = f"{prefix}_voice.mp3"
    srt_path = f"{prefix}_captions.srt"
    try:
        asyncio.run(_edge_async(text, voice, mp3_path, srt_path))
        if not os.path.exists(mp3_path) or os.path.getsize(mp3_path) == 0:
            return []
        return [mp3_path, srt_path]
    except Exception as e:
        print("Edge-TTS warning:", e)
        return []


def generate_voice_assets(script_text, voice, style, edge_name, prefix):
    """Returns (files, engine_name)."""
    text = clean_prompt(script_text)
    if not text:
        return [], "koi script nahi"
    files = gemini_voice(text, voice, style, prefix)
    if files:
        return files, f"Gemini insani awaz ({voice})"
    files = edge_voice(text, edge_name, prefix)
    if files:
        return files, "BACKUP robotic awaz (Gemini fail hui, logs dekhein)"
    return [], "audio fail"


# ================== CONTENT ==================
def build_islamic_package(history):
    past_topics = history.get("islamic_topics", [])
    pending_p2 = history.get("pending_islamic_part2")
    run_num = int(history.get("run_count", 0))
    avoid = ", ".join(past_topics[-25:]) if past_topics else "None yet"

    if pending_p2:
        series_instruction = (
            f"THIS IS PART 2 (CONCLUSION) OF A 2-PART SERIES!\n"
            f"Previous Part 1 Title: '{pending_p2.get('title')}'\n"
            f"Part 1 Cliffhanger Ending: '{pending_p2.get('cliffhanger')}'\n"
            "Resolve that cliffhanger immediately in 0-3s, deliver the inspiring conclusion over ~64 seconds, and loop smoothly back to line 1."
        )
        part_tag = "Part 2 of 2 (Finale)"
    elif run_num % 3 == 1:
        series_instruction = (
            "THIS IS PART 1 OF A 2-PART CLIFFHANGER SERIES!\n"
            "Build suspense around a true Prophet/Animal miracle or Islamic historical mystery over ~64 seconds, ending at 58-64s with a gripping cliffhanger ('Part 2 is pinned on profile')."
        )
        part_tag = "Part 1 of 2 (Cliffhanger)"
    else:
        series_instruction = (
            "STANDALONE COMPLETE EPISODE (~64 seconds): Open with a 'Spot the Miracle / Quiz' hook in 0-3s and loop back into line 1."
        )
        part_tag = "Standalone Complete"

    prompt = f"""
You are an elite viral documentary & storytelling director for 'NOOR-e-Eman'.
UNIVERSAL FAMILY APPEAL: Captivate BOTH kids (8-14) and adults (18-65) like an IMAX National Geographic documentary.

EPISODE TYPE (follow strictly):
{series_instruction}

STRICT ISLAMIC & VISUAL ACCURACY RULES:
- NEVER depict Prophets or Sahaba faces (use nature, wildlife, cosmic/ocean wonders, distant silhouettes, symbolic objects).
- Strictly follow Quran and authentic Hadith facts. DO NOT invent unconfirmed details (for example, do NOT say 'three days' inside the whale; say 'in darkness and silence').
- STRICT SCENE-TO-SFX TIMELINE MATCH: Every scene visual and SFX cue must match that exact moment of the story (for example: underwater/whale-belly scenes = darkness, water, whale song ONLY; NO trees, NO leaves, NO green fields underwater. Put yaqteen gourd vine ONLY outside on the shore AFTER leaving the whale).

DURATION REQUIREMENT — MINIMUM 1 FULL MINUTE (64 SECONDS):
- Total video length MUST be 64 seconds across EXACTLY 8 scenes (8 seconds each: 0-8s to 56-64s).
- 'voiceover_script' (English): MUST be 150 to 170 words for calm cinematic narration (~64-74 seconds at natural documentary pace). Do NOT write a short 35s script.
- 'voiceover_script_urdu' (Pakistani Urdu): MUST be 140 to 165 words written ONLY in proper Urdu Unicode script (NOT Roman Urdu, NO English sentences inside). Natural, fluent, respectful Pakistani Urdu — never awkward word-for-word translations (use 'وہیل مچھلی کے پیٹ میں' NOT 'baleen ke pet mein'; end cliffhangers naturally with 'آگے کیا ہوا؟').

4 ALL-AGE CATEGORIES:
1. True Animal & Prophet Miracles (Cave Thawr spider & dove, Sulaiman's Hoopoe, Yunus & the whale, Ashab al-Kahf's dog).
2. Quran & Science / Cosmic Wonders (two seas not mixing, ants talking, iron from space, mountains as pegs).
3. True Islamic History & Justice Twists (Caliph in court, Saladin & lost child, Uthman's well).
4. Amazing Sunnah Habits & Brain Science.

PROMPT RULES:
- IMAGE PROMPTS (45-65 words EACH): Exact foreground textures, midground action, epic background, volumetric lighting, 35mm anamorphic lens, f/1.8 depth of field, 8K ultra-photorealistic IMAX film still, vertical 9:16, consistent color tone across scenes, no Prophet/Sahaba faces, no text, no watermark.
- MOTION PROMPTS (25-40 words EACH): Smooth camera motion + realistic environmental/wildlife physics, 24fps cinematic motion, no distortion.
- BILIBILI FIELDS: Title max 75 characters, NO emojis in bilibili_title or bilibili_description.

Avoid past topics: {avoid}

Return strict JSON:
{{
  "series_status": "{part_tag}",
  "category": "Wildlife Miracle / Quran & Science / History Twist / Sunnah Science",
  "topic_title": "Catchy all-age title",
  "cliffhanger_summary": "If Part 1, exact cliffhanger for tomorrow; else empty string",
  "silent_scroll_hook_en": "Bold English 0-3s hook (6-9 words)",
  "silent_scroll_hook_urdu": "Natural Pakistani Urdu script hook",
  "voiceover_script": "Full 64-74 second gripping English narration (150-170 words)",
  "voiceover_script_urdu": "Same full narration in natural Pakistani Urdu script ONLY (140-165 words)",
  "pinned_comment_question": "High-reply question to pin in comments",
  "asmr_sfx_cues": "Exact sound effects timeline matching 0-64s across all 8 scenes",
  "scenes": [
    {{"sec": "0-8s", "image_prompt": "45-65 word prompt", "motion_prompt": "25-40 word prompt", "capcut_edit": "1-line tip"}}
  ],
  "caption_en_and_urdu": "Viral English caption + Urdu emotional line + 6 hashtags",
  "bilibili_title": "Plain English title under 75 chars with ZERO emojis",
  "bilibili_description": "Plain text description with ZERO emojis"
}}
The "scenes" array MUST contain EXACTLY 8 objects: 0-8s, 8-16s, 16-24s, 24-32s, 32-40s, 40-48s, 48-56s, 56-64s.
""" + WRITING_RULE
    pkg = ask_ai_json(prompt, ("topic_title", "voiceover_script", "voiceover_script_urdu", "scenes"), 8)
    pkg["series_status"] = part_tag  # AI par bharosa nahi, code khud set karta hai
    return pkg


def build_emotional_story_package(history):
    past_titles = history.get("story_titles", [])
    avoid = ", ".join(past_titles[-25:]) if past_titles else "None yet"

    first_seed = (
        "EPISODE 1 SPECIAL THEME: Create an unforgettable tearjerker like 'The Race for Mom's Shoes' — "
        "a poor child with taped-up broken shoes enters a school race, falls at the start while rich kids laugh, "
        "runs barefoot after noticing his mother hiding tears in torn slippers, wins the prize box of new shoes, "
        "and kneels to put the new shoes on his mother's feet."
        if not past_titles else
        "Create a BRAND-NEW deeply emotional, tearjerker, heartwarming human story (family sacrifice, quiet kindness, "
        "dignity in hardship, parent-child love, elderly loneliness broken by a child, or helping a stranger). "
        "NO horror, NO thriller, NO crime, NO sci-fi robots."
    )

    prompt = f"""
You are a master visual storyteller creating a 65-SECOND (1 minute+) emotional short for 'HEARTSTRINGS STORIES'.
This video must hit the heart of viewers in EVERY country (YouTube Shorts, TikTok, Instagram Reels, AND Bilibili) — it works completely silent with music OR with the included English/Urdu narrator voiceovers.

{first_seed}

DURATION REQUIREMENT — MINIMUM 1 FULL MINUTE (65 SECONDS):
- Total video length MUST be 65 seconds across EXACTLY 12 scenes (0-5s to 59-65s).
- 'optional_voiceover' (English): MUST be 145 to 165 words for calm poetic narration (~62-72 seconds).
- 'optional_voiceover_urdu' (Pakistani Urdu): MUST be 135 to 155 words written ONLY in natural Pakistani Urdu Unicode script (NOT Roman Urdu, NO awkward translations).

STRICT STORY & VISUAL FORMULAS:
1. S.T.E.P. Structure:
   - S (Situation + 0-5s Hook): Immediate visual tension/heartbreak in the very first frame.
   - T (Trigger): One quiet emotional detail that changes the character's heart.
   - E (Effort): Painful, determined sacrifice or silent struggle built across the middle scenes.
   - P (Payoff / Emotional Twist): An unforgettable heartwarming twist that brings tears of joy.
2. F.R.A.M. Scene Formula (12 cinematic scenes, 5-6 seconds each for 65s total):
   - Focus Point + Real Setting + Action Before Freeze (capture the instant RIGHT BEFORE the movement happens so video AI animates smoothly!) + Mood Capture.
3. CHARACTER CONSISTENCY: Define exact clothes, hair, and colors in Scene 1 and repeat them briefly in every scene so the characters look identical across all 12 shots.
4. IMAGE PROMPTS (40-58 words EACH): Warm cinematic 3D Pixar-meets-feature-film realism, expressive eyes, natural lighting, shallow depth of field, vertical 9:16, no text, no watermark, no dialogue bubbles.
5. MOTION PROMPTS (22-35 words EACH): Subtle realistic human movement, tears/wind/dust physics, smooth 24fps camera push/pan, zero distortion.
6. BILIBILI FIELDS: Title max 75 characters, ZERO emojis in bilibili_title or bilibili_description.

Avoid past titles: {avoid}

Return strict JSON:
{{
  "story_title": "Emotional short title",
  "step_summary": "S: ... | T: ... | E: ... | P: ...",
  "character_lock": "Exact visual description of the 2 main characters (clothes, age, colors) for consistency",
  "onscreen_end_question": "Short emotional question for viewers to comment",
  "music_and_sfx": "Soft piano/strings timeline (0-65s) + natural ambient SFX",
  "optional_voiceover": "Full 62-72 second poetic English narration (145-165 words)",
  "optional_voiceover_urdu": "Same full narration in natural Pakistani Urdu script ONLY (135-155 words)",
  "scenes": [
    {{"sec": "0-5s", "image_prompt": "40-58 word F.R.A.M. prompt", "motion_prompt": "22-35 word motion prompt", "capcut_edit": "1-line cut/SFX tip"}}
  ],
  "caption_and_hashtags": "Heart-touching caption + 6 hashtags",
  "bilibili_title": "Plain English title under 75 chars with ZERO emojis",
  "bilibili_description": "Plain text description with ZERO emojis"
}}
The "scenes" array MUST contain EXACTLY 12 objects: 0-5s, 5-10s, 10-15s, 15-20s, 20-25s, 25-30s, 30-35s, 35-41s, 41-47s, 47-53s, 53-59s, 59-65s.
""" + WRITING_RULE
    return ask_ai_json(prompt, ("story_title", "optional_voiceover", "optional_voiceover_urdu", "scenes"), 12)


def _tips(pkg):
    return "\n".join(
        f"• Scene {i} ({sc.get('sec', '')}): {sc.get('capcut_edit', '')}"
        for i, sc in enumerate(pkg.get("scenes") or [], 1)
    )


def format_islamic_header(now_str, pkg):
    return (
        f"🕌 **CHANNEL 1: NOOR-e-Eman ({pkg.get('series_status', '')} | 64s) — {now_str}**\n"
        f"🏷️ **Category:** `{pkg.get('category', '')}` | 📌 **Topic:** `{pkg.get('topic_title', '')}`\n"
        f"🪝 **0-3s English Hook:** {pkg.get('silent_scroll_hook_en', '')}\n"
        f"🇵🇰 **0-3s Urdu Hook:** {pkg.get('silent_scroll_hook_urdu', '')}\n"
        f"💬 **Pinned Comment:** {pkg.get('pinned_comment_question', '')}\n"
        f"🔊 **SFX (0-64s):** {pkg.get('asmr_sfx_cues', '')}\n\n"
        f"✂️ **CapCut Edit Tips (8 scenes × 8s = 64s):**\n{_tips(pkg)}\n\n"
        f"📲 **YT/TikTok Caption:** {pkg.get('caption_en_and_urdu', '')}\n\n"
        f"📺 **Bilibili Title (No Emoji):** {pkg.get('bilibili_title', '')}\n"
        f"📝 **Bilibili Desc (No Emoji):** {pkg.get('bilibili_description', '')}\n\n"
        f"👇 *Neeche scripts aur har Scene ka Image/Motion Prompt alag message mein hai.*"
    )


def format_story_header(now_str, pkg):
    return (
        f"❤️ **CHANNEL 2: HEARTSTRINGS STORIES (65s Emotional Short) — {now_str}**\n"
        f"🎬 **Title:** `{pkg.get('story_title', '')}`\n"
        f"🧩 **S.T.E.P.:** {pkg.get('step_summary', '')}\n"
        f"👤 **Character Lock:** {pkg.get('character_lock', '')}\n"
        f"💬 **End Screen / Pinned Question:** {pkg.get('onscreen_end_question', '')}\n"
        f"🎹 **Music & SFX (0-65s):** {pkg.get('music_and_sfx', '')}\n\n"
        f"✂️ **CapCut Edit Tips (12 scenes = 65s):**\n{_tips(pkg)}\n\n"
        f"📲 **YT/TikTok Caption:** {pkg.get('caption_and_hashtags', '')}\n\n"
        f"📺 **Bilibili Title (No Emoji):** {pkg.get('bilibili_title', '')}\n"
        f"📝 **Bilibili Desc (No Emoji):** {pkg.get('bilibili_description', '')}\n\n"
        f"👇 *Neeche scripts aur har Scene ka Image/Motion Prompt alag message mein hai.*"
    )


def run_islamic(now_str, history):
    pkg = build_islamic_package(history)
    en = (pkg.get("voiceover_script") or "").strip()
    ur = (pkg.get("voiceover_script_urdu") or "").strip()
    print(f"NOOR-e-Eman words -> EN: {len(en.split())}, UR: {len(ur.split())}")

    en_files, en_engine = generate_voice_assets(en, ISLAMIC_VOICE, ISLAMIC_STYLE, EDGE_EN_VOICE, "NOOR_e_Eman_EN")
    ur_files, ur_engine = [], "Urdu script nahi mili"
    if has_urdu_script(ur):
        ur_files, ur_engine = generate_voice_assets(ur, ISLAMIC_VOICE, ISLAMIC_STYLE, EDGE_UR_VOICE, "NOOR_e_Eman_UR")

    send_package_separately(
        "islamic", format_islamic_header(now_str, pkg), en, ur, pkg.get("scenes"),
        en_files, ur_files,
        f"🇬🇧 **NOOR-e-Eman ENGLISH** — {en_engine}",
        f"🇵🇰 **NOOR-e-Eman URDU** — {ur_engine}",
    )

    # History sirf kamyab send ke BAAD badalti hai
    history["islamic_topics"].append(pkg["topic_title"])
    if history.get("pending_islamic_part2"):
        history["pending_islamic_part2"] = None
    elif pkg["series_status"].startswith("Part 1"):
        history["pending_islamic_part2"] = {
            "title": pkg.get("topic_title", ""),
            "cliffhanger": pkg.get("cliffhanger_summary") or en[-300:],
        }


def run_story(now_str, history):
    pkg = build_emotional_story_package(history)
    en = (pkg.get("optional_voiceover") or "").strip()
    ur = (pkg.get("optional_voiceover_urdu") or "").strip()
    print(f"HEARTSTRINGS words -> EN: {len(en.split())}, UR: {len(ur.split())}")

    en_files, en_engine = generate_voice_assets(en, STORY_VOICE, STORY_STYLE, EDGE_EN_VOICE, "Heartstrings_EN")
    ur_files, ur_engine = [], "Urdu script nahi mili"
    if has_urdu_script(ur):
        ur_files, ur_engine = generate_voice_assets(ur, STORY_VOICE, STORY_STYLE, EDGE_UR_VOICE, "Heartstrings_UR")

    send_package_separately(
        "story", format_story_header(now_str, pkg), en, ur, pkg.get("scenes"),
        en_files, ur_files,
        f"🇬🇧 **HEARTSTRINGS ENGLISH** — {en_engine}",
        f"🇵🇰 **HEARTSTRINGS URDU** — {ur_engine}",
    )
    history["story_titles"].append(pkg["story_title"])


def main():
    now_str = datetime.now(PKT).strftime("%a %d %b %Y — %I:%M %p PKT")
    history = load_history()
    history["run_count"] = int(history.get("run_count", 0)) + 1
    failed = []

    for name, channel, runner in (
        ("NOOR-e-Eman", "islamic", run_islamic),
        ("HEARTSTRINGS STORIES", "story", run_story),
    ):
        try:
            draft = copy.deepcopy(history)  # fail ho to purani history mehfooz
            runner(now_str, draft)
            history = draft
            save_history(history)
            print(f"{name} sent successfully.")
        except Exception as e:
            failed.append(name)
            err_msg = f"⚠️ **{name} Error ({now_str}):** `{str(e)[:400]}`"
            print(err_msg)
            try:
                send_single_msg(get_webhook(channel), err_msg)
            except Exception:
                pass
        time.sleep(2.0)

    if failed:
        raise RuntimeError("In channels mein error aaya: " + ", ".join(failed))
    print("Both daily content packages sent cleanly.")


if __name__ == "__main__":
    main()
