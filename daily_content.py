import os
import re
import json
import time
import asyncio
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

# Voice Settings (Female Urdu voice ke liye "ur-PK-UzmaNeural" use kar sakte hain)
EN_VOICE = "en-US-AndrewMultilingualNeural"
UR_VOICE = "ur-PK-AsadNeural"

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
    if channel_type == "islamic":
        u = (os.getenv("ISLAMIC_WEBHOOK") or "").strip()
        if u:
            return u
    if channel_type == "story":
        u = (os.getenv("STORY_WEBHOOK") or "").strip()
        if u:
            return u

    for key in ("CONTENT_WEBHOOK", "DISCORD_WEBHOOK", "DISCORD_WEBHOOK_URL"):
        val = (os.getenv(key) or "").strip()
        if val:
            return val
    raise RuntimeError("CONTENT_WEBHOOK / DISCORD_WEBHOOK / DISCORD_WEBHOOK_URL secret missing hai!")


def has_urdu_script(text):
    return bool(re.search(r"[\u0600-\u06FF]", text or ""))


def clean_prompt(text):
    t = (text or "").strip()
    t = re.sub(r"^```(?:text)?\s*|\s*```$", "", t, flags=re.IGNORECASE).strip()
    t = re.sub(
        r"^(?:\*\*|#|\s)*(?:image\s*prompt|motion\s*prompt|scene\s*\d+|shot\s*\d+|prompt\s*\d+)\s*[:\-–]?\s*(?:\*\*)?\s*",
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
            chunks.append(line[:limit])
            line = line[limit:]
        if len(cur) + len(line) + 1 > limit:
            if cur.strip():
                chunks.append(cur.strip())
            cur = line + "\n"
        else:
            cur += line + "\n"
    if cur.strip():
        chunks.append(cur.strip())
    return chunks


def send_single_msg(url, content, retries=4):
    msg = (content or "").strip()
    if not msg:
        return
    for ch in split_chunks(msg, limit=1900):
        for _ in range(retries):
            r = requests.post(url, json={"content": ch}, timeout=25)
            if r.status_code == 429:
                wait = 2.5
                try:
                    wait = float(r.json().get("retry_after", 2.5))
                except Exception:
                    pass
                time.sleep(min(wait, 10.0) + 0.5)
                continue
            if r.status_code not in (200, 204):
                print("Discord warning:", r.status_code, r.text[:250])
            break
        time.sleep(1.05)


def send_files(url, files_list, label="Voiceover & Subtitles"):
    valid_files = [p for p in (files_list or []) if p and os.path.exists(p) and os.path.getsize(p) > 0]
    if not valid_files:
        return
    opened = []
    try:
        multipart = {}
        for idx, fpath in enumerate(valid_files):
            fh = open(fpath, "rb")
            opened.append(fh)
            mime = "audio/mpeg" if fpath.endswith(".mp3") else "text/plain; charset=utf-8"
            multipart[f"files[{idx}]"] = (os.path.basename(fpath), fh, mime)
        for _ in range(3):
            for fh in opened:
                fh.seek(0)
            r = requests.post(url, data={"content": label}, files=multipart, timeout=60)
            if r.status_code == 429:
                wait = 3.0
                try:
                    wait = float(r.json().get("retry_after", 3.0))
                except Exception:
                    pass
                time.sleep(min(wait, 10.0) + 0.5)
                continue
            if r.status_code not in (200, 204):
                print("Media upload warning:", r.status_code, r.text[:250])
            break
    finally:
        for fh in opened:
            fh.close()
    time.sleep(1.0)


def send_package_separately(
    channel_type,
    header_text,
    en_voiceover_text,
    ur_voiceover_text,
    scenes,
    en_files,
    ur_files,
    en_audio_label,
    ur_audio_label,
):
    url = get_webhook(channel_type)

    # 1. Summary Header (Title, Hooks, SFX, CapCut Tips, Captions, Bilibili Info)
    send_single_msg(url, header_text)

    # 2A. Pure Copyable English Voiceover Script
    vo_en = clean_prompt(en_voiceover_text)
    if vo_en:
        send_single_msg(url, "🇬🇧 **English Voiceover Script ↓ (sirf script hai, seedha copy karein):**")
        send_single_msg(url, vo_en)

    # 2B. Pure Copyable Urdu Voiceover Script
    vo_ur = clean_prompt(ur_voiceover_text)
    if vo_ur:
        send_single_msg(url, "🇵🇰 **Urdu Voiceover Script ↓ (sirf script hai, seedha copy karein):**")
        send_single_msg(url, vo_ur)

    # 3. Every Scene's Image & Motion Prompt in its OWN pure message (1-tap copy on mobile!)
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

    # 4. English & Urdu MP3 + SRT attachments (separate clear uploads)
    send_files(url, en_files, en_audio_label)
    send_files(url, ur_files, ur_audio_label)


def load_history():
    if os.path.exists(HISTORY_FILE):
        try:
            with open(HISTORY_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    data.setdefault("islamic_topics", [])
                    data.setdefault("story_titles", [])
                    data.setdefault("mystery_titles", [])
                    data.setdefault("pending_islamic_part2", None)
                    data.setdefault("run_count", 0)
                    return data
        except Exception as e:
            print("History load warning:", e)
    return {
        "islamic_topics": [],
        "story_titles": [],
        "mystery_titles": [],
        "pending_islamic_part2": None,
        "run_count": 0,
    }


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
    if start != -1 and end != -1 and end > start:
        blob = raw[start:end + 1]
        try:
            return json.loads(blob)
        except json.JSONDecodeError:
            cleaned = re.sub(r",\s*([}\]])", r"\1", blob)
            return json.loads(cleaned, strict=False)
    raise ValueError("Valid JSON not found")


def discover_gemini_models(key):
    preferred = ["gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-2.5-pro", "gemini-2.0-flash"]
    try:
        r = requests.get(
            "https://generativelanguage.googleapis.com/v1beta/models",
            headers={"x-goog-api-key": key},
            timeout=15,
        )
        if r.status_code == 200:
            found = []
            for m in r.json().get("models", []):
                methods = m.get("supportedGenerationMethods") or []
                name = (m.get("name") or "").replace("models/", "")
                if "generateContent" in methods and "gemini" in name.lower():
                    if not any(x in name.lower() for x in ("embedding", "imagen", "veo", "tts", "image", "audio")):
                        found.append(name)
            if found:
                return ([x for x in preferred if x in found] + [x for x in found if x not in preferred])[:5]
    except Exception:
        pass
    return preferred


def ask_ai_json(prompt, required_keys=None):
    errors = []
    key = os.getenv("GROQ_API_KEY", "").strip()
    if key:
        try:
            client = Groq(api_key=key, timeout=75.0)
            models = [m.id for m in client.models.list().data if getattr(m, "active", True)]
            chat = [m for m in models if not any(k in m.lower() for k in NON_CHAT)]
            ranked = [m for m in PREFERRED if m in chat] + [m for m in sorted(chat) if m not in PREFERRED]
            for m in ranked[:8]:
                try:
                    kwargs = {
                        "model": m,
                        "temperature": 0.75,
                        "max_tokens": 4096,
                        "messages": [
                            {
                                "role": "system",
                                "content": "Return ONLY a single valid JSON object. No markdown fences, no commentary, no thinking tags.",
                            },
                            {"role": "user", "content": prompt},
                        ],
                    }
                    try:
                        r = client.chat.completions.create(
                            **kwargs,
                            response_format={"type": "json_object"},
                        )
                    except Exception as rf_err:
                        err_l = str(rf_err).lower()
                        if "response_format" in err_l or "json" in err_l:
                            r = client.chat.completions.create(**kwargs)
                        else:
                            raise
                    parsed = parse_json_obj(r.choices[0].message.content or "")
                    if required_keys:
                        missing = [k for k in required_keys if not parsed.get(k)]
                        if missing:
                            raise ValueError(f"Missing keys: {missing}")
                    return parsed
                except Exception as e:
                    errors.append(f"Groq/{m}: {str(e)[:90]}")
        except Exception as e:
            errors.append(f"GroqList: {str(e)[:90]}")

    g_key = os.getenv("GEMINI_API_KEY", "").strip()
    if g_key:
        for model in discover_gemini_models(g_key):
            try:
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
                body = {
                    "contents": [{"parts": [{"text": "Return ONLY a single valid JSON object.\n\n" + prompt}]}],
                    "generationConfig": {
                        "temperature": 0.75,
                        "maxOutputTokens": 8192,
                        "responseMimeType": "application/json",
                    },
                }
                r = requests.post(url, json=body, headers={"x-goog-api-key": g_key}, timeout=65)
                if r.status_code == 200:
                    parts = r.json()["candidates"][0]["content"]["parts"]
                    txt = "\n".join(p.get("text", "") for p in parts if p.get("text")).strip()
                    if txt:
                        parsed = parse_json_obj(txt)
                        if required_keys:
                            missing = [k for k in required_keys if not parsed.get(k)]
                            if missing:
                                raise ValueError(f"Missing keys: {missing}")
                        return parsed
                    errors.append(f"Gemini/{model}: Empty text")
                else:
                    errors.append(f"Gemini/{model}: HTTP {r.status_code} {r.text[:80]}")
            except Exception as e:
                errors.append(f"Gemini/{model}: {str(e)[:90]}")

    raise RuntimeError("AI keys fail ho gayin: " + " | ".join(errors[:8]))


def _srt_ts(sec):
    ms = int(round(max(0.0, sec) * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _build_srt_from_chunks(text, start_s, end_s, words_per_cue=4):
    tokens = (text or "").split()
    if not tokens:
        return []
    total_dur = max(end_s - start_s, 0.5)
    groups = [tokens[i:i + words_per_cue] for i in range(0, len(tokens), words_per_cue)]
    step = total_dur / len(groups)
    out = []
    for idx, grp in enumerate(groups):
        c_start = start_s + idx * step
        c_end = start_s + (idx + 1) * step
        out.append((c_start, c_end, " ".join(grp)))
    return out


async def _synth_async(text, voice, rate, pitch, mp3_path, srt_path):
    comm = edge_tts.Communicate(text, voice=voice, rate=rate, pitch=pitch)
    word_events = []
    sent_events = []
    with open(mp3_path, "wb") as af:
        async for chunk in comm.stream():
            ctype = chunk.get("type")
            if ctype == "audio":
                af.write(chunk["data"])
            elif ctype == "WordBoundary":
                start_s = float(chunk.get("offset", 0)) / 10_000_000.0
                dur_s = float(chunk.get("duration", 0)) / 10_000_000.0
                wtxt = (chunk.get("text") or "").strip()
                if wtxt:
                    word_events.append((start_s, start_s + max(dur_s, 0.2), wtxt))
            elif ctype == "SentenceBoundary":
                start_s = float(chunk.get("offset", 0)) / 10_000_000.0
                dur_s = float(chunk.get("duration", 0)) / 10_000_000.0
                stxt = (chunk.get("text") or "").strip()
                if stxt:
                    sent_events.append((start_s, start_s + max(dur_s, 0.4), stxt))

    cues = []
    if word_events:
        for i in range(0, len(word_events), 4):
            grp = word_events[i:i + 4]
            cues.append((grp[0][0], grp[-1][1], " ".join(x[2] for x in grp)))
    elif sent_events:
        for s_start, s_end, s_txt in sent_events:
            cues.extend(_build_srt_from_chunks(s_txt, s_start, s_end, words_per_cue=4))
    else:
        est_dur = max(60.0, len((text or "").split()) / 2.2)
        cues = _build_srt_from_chunks(text, 0.0, est_dur, words_per_cue=4)

    srt_lines = [
        f"{idx}\n{_srt_ts(c_start)} --> {_srt_ts(c_end)}\n{c_txt}\n"
        for idx, (c_start, c_end, c_txt) in enumerate(cues, 1)
    ]
    with open(srt_path, "w", encoding="utf-8") as sf:
        sf.write("\n".join(srt_lines))


def generate_voice_assets(script_text, voice, rate, pitch, prefix):
    if not HAS_EDGE_TTS:
        print("Edge-TTS warning: edge-tts library installed nahi hai.")
        return []
    text = (script_text or "").strip()
    if not text:
        return []
    mp3_path = f"{prefix}_voice.mp3"
    srt_path = f"{prefix}_captions.srt"
    try:
        asyncio.run(_synth_async(text, voice, rate, pitch, mp3_path, srt_path))
        if not os.path.exists(mp3_path) or os.path.getsize(mp3_path) == 0:
            if os.path.exists(mp3_path):
                os.remove(mp3_path)
            print(f"Edge-TTS warning: {mp3_path} empty bani.")
            return []
        out = [mp3_path]
        if os.path.exists(srt_path) and os.path.getsize(srt_path) > 0:
            out.append(srt_path)
        return out
    except Exception as e:
        print("Edge-TTS warning:", e)
        return []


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
  "voiceover_script_urdu": "Same full 64-74 second gripping narration in natural Pakistani Urdu script ONLY (140-165 words)",
  "pinned_comment_question": "High-reply question to pin in comments",
  "asmr_sfx_cues": "Exact sound effects timeline matching 0-64s across all 8 scenes",
  "scenes": [
    {{"sec": "0-8s", "image_prompt": "45-65 word prompt", "motion_prompt": "25-40 word prompt", "capcut_edit": "1-line tip"}},
    {{"sec": "8-16s", "image_prompt": "...", "motion_prompt": "...", "capcut_edit": "..."}},
    {{"sec": "16-24s", "image_prompt": "...", "motion_prompt": "...", "capcut_edit": "..."}},
    {{"sec": "24-32s", "image_prompt": "...", "motion_prompt": "...", "capcut_edit": "..."}},
    {{"sec": "32-40s", "image_prompt": "...", "motion_prompt": "...", "capcut_edit": "..."}},
    {{"sec": "40-48s", "image_prompt": "...", "motion_prompt": "...", "capcut_edit": "..."}},
    {{"sec": "48-56s", "image_prompt": "...", "motion_prompt": "...", "capcut_edit": "..."}},
    {{"sec": "56-64s", "image_prompt": "...", "motion_prompt": "...", "capcut_edit": "..."}}
  ],
  "caption_en_and_urdu": "Viral English caption + Urdu emotional line + 6 hashtags",
  "bilibili_title": "Plain English title under 75 chars with ZERO emojis",
  "bilibili_description": "Plain text description with ZERO emojis"
}}
"""
    return ask_ai_json(prompt, required_keys=("topic_title", "voiceover_script", "scenes"))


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
  "optional_voiceover_urdu": "Same full 62-72 second poetic narration in natural Pakistani Urdu script ONLY (135-155 words)",
  "scenes": [
    {{"sec": "0-5s", "image_prompt": "40-58 word F.R.A.M. prompt", "motion_prompt": "22-35 word motion prompt", "capcut_edit": "1-line cut/SFX tip"}},
    {{"sec": "5-10s", "image_prompt": "...", "motion_prompt": "...", "capcut_edit": "..."}},
    {{"sec": "10-15s", "image_prompt": "...", "motion_prompt": "...", "capcut_edit": "..."}},
    {{"sec": "15-20s", "image_prompt": "...", "motion_prompt": "...", "capcut_edit": "..."}},
    {{"sec": "20-25s", "image_prompt": "...", "motion_prompt": "...", "capcut_edit": "..."}},
    {{"sec": "25-30s", "image_prompt": "...", "motion_prompt": "...", "capcut_edit": "..."}},
    {{"sec": "30-35s", "image_prompt": "...", "motion_prompt": "...", "capcut_edit": "..."}},
    {{"sec": "35-41s", "image_prompt": "...", "motion_prompt": "...", "capcut_edit": "..."}},
    {{"sec": "41-47s", "image_prompt": "...", "motion_prompt": "...", "capcut_edit": "..."}},
    {{"sec": "47-53s", "image_prompt": "...", "motion_prompt": "...", "capcut_edit": "..."}},
    {{"sec": "53-59s", "image_prompt": "...", "motion_prompt": "...", "capcut_edit": "..."}},
    {{"sec": "59-65s", "image_prompt": "...", "motion_prompt": "...", "capcut_edit": "..."}}
  ],
  "caption_and_hashtags": "Heart-touching caption + 6 hashtags",
  "bilibili_title": "Plain English title under 75 chars with ZERO emojis",
  "bilibili_description": "Plain text description with ZERO emojis"
}}
"""
    return ask_ai_json(prompt, required_keys=("story_title", "scenes"))


def format_islamic_header(now_str, pkg):
    tips = "\n".join(
        f"• Scene {i} ({sc.get('sec', '')}): {sc.get('capcut_edit', '')}"
        for i, sc in enumerate(pkg.get("scenes") or [], 1)
    )
    return (
        f"🕌 **CHANNEL 1: NOOR-e-Eman ({pkg.get('series_status', 'All-Age Epic')} | 64s) — {now_str}**\n"
        f"🏷️ **Category:** `{pkg.get('category', '')}` | 📌 **Topic:** `{pkg.get('topic_title', '')}`\n"
        f"🪝 **0-3s English Hook:** {pkg.get('silent_scroll_hook_en', '')}\n"
        f"🇵🇰 **0-3s Urdu Hook:** {pkg.get('silent_scroll_hook_urdu', '')}\n"
        f"💬 **Pinned Comment:** {pkg.get('pinned_comment_question', '')}\n"
        f"🔊 **SFX (0-64s):** {pkg.get('asmr_sfx_cues', '')}\n\n"
        f"✂️ **CapCut Edit Tips (8 scenes × 8s = 64s):**\n{tips}\n\n"
        f"📲 **YT/TikTok Caption:** {pkg.get('caption_en_and_urdu', '')}\n\n"
        f"📺 **Bilibili Title (No Emoji):** {pkg.get('bilibili_title', '')}\n"
        f"📝 **Bilibili Desc (No Emoji):** {pkg.get('bilibili_description', '')}\n\n"
        f"👇 *Neeche English + Urdu scripts aur har Scene ka Image/Motion Prompt **alag saaf message** mein hai — 1-tap copy karein!*"
    )


def format_story_header(now_str, pkg):
    tips = "\n".join(
        f"• Scene {i} ({sc.get('sec', '')}): {sc.get('capcut_edit', '')}"
        for i, sc in enumerate(pkg.get("scenes") or [], 1)
    )
    return (
        f"❤️ **CHANNEL 2: HEARTSTRINGS STORIES (65s Emotional Short) — {now_str}**\n"
        f"🎬 **Title:** `{pkg.get('story_title', '')}`\n"
        f"🧩 **S.T.E.P.:** {pkg.get('step_summary', '')}\n"
        f"👤 **Character Lock:** {pkg.get('character_lock', '')}\n"
        f"💬 **End Screen / Pinned Question:** {pkg.get('onscreen_end_question', '')}\n"
        f"🎹 **Music & SFX (0-65s):** {pkg.get('music_and_sfx', '')}\n\n"
        f"✂️ **CapCut Edit Tips (12 scenes, 5–6s/scene = 65s):**\n{tips}\n\n"
        f"📲 **YT/TikTok Caption:** {pkg.get('caption_and_hashtags', '')}\n\n"
        f"📺 **Bilibili Title (No Emoji):** {pkg.get('bilibili_title', '')}\n"
        f"📝 **Bilibili Desc (No Emoji):** {pkg.get('bilibili_description', '')}\n\n"
        f"👇 *Neeche English + Urdu scripts aur har Scene ka Image/Motion Prompt **alag saaf message** mein hai — 1-tap copy karein!*"
    )


def main():
    now_str = datetime.now(PKT).strftime("%a %d %b %Y — %I:%M %p PKT")
    history = load_history()
    history["run_count"] = int(history.get("run_count", 0)) + 1
    had_error = False

    # --- CHANNEL 1: NOOR-e-Eman (Independent block) ---
    try:
        islamic_pkg = build_islamic_package(history)
        if islamic_pkg.get("topic_title"):
            history["islamic_topics"].append(islamic_pkg["topic_title"])

        if history.get("pending_islamic_part2"):
            history["pending_islamic_part2"] = None
        elif "Part 1" in str(islamic_pkg.get("series_status", "")) and islamic_pkg.get("cliffhanger_summary"):
            history["pending_islamic_part2"] = {
                "title": islamic_pkg.get("topic_title", ""),
                "cliffhanger": islamic_pkg.get("cliffhanger_summary", ""),
            }

        en_script = (islamic_pkg.get("voiceover_script") or "").strip()
        ur_script = (islamic_pkg.get("voiceover_script_urdu") or "").strip()
        print(f"NOOR-e-Eman word counts -> EN: {len(en_script.split())}, UR: {len(ur_script.split())}")

        islamic_en_files = generate_voice_assets(en_script, EN_VOICE, "-4%", "-2Hz", "NOOR_e_Eman_EN")

        islamic_ur_files = []
        if has_urdu_script(ur_script):
            islamic_ur_files = generate_voice_assets(ur_script, UR_VOICE, "-4%", "-1Hz", "NOOR_e_Eman_UR")
        else:
            print("NOOR-e-Eman Urdu TTS skipped: voiceover_script_urdu mein Urdu script nahi mili.")

        send_package_separately(
            "islamic",
            format_islamic_header(now_str, islamic_pkg),
            en_script,
            ur_script,
            islamic_pkg.get("scenes") or [],
            islamic_en_files,
            islamic_ur_files,
            "🇬🇧 **NOOR-e-Eman ENGLISH Voiceover (.mp3) & CapCut Subtitles (.srt):**",
            "🇵🇰 **NOOR-e-Eman URDU Voiceover (.mp3) & CapCut Subtitles (.srt):**",
        )
        save_history(history)
        print("Channel 1 (NOOR-e-Eman) sent successfully.")
    except Exception as e:
        had_error = True
        err_msg = f"⚠️ **NOOR-e-Eman Error ({now_str}):** `{str(e)[:400]}`"
        print(err_msg)
        try:
            send_single_msg(get_webhook("islamic"), err_msg)
        except Exception:
            pass

    time.sleep(2.0)

    # --- CHANNEL 2: HEARTSTRINGS STORIES (Independent block) ---
    try:
        story_pkg = build_emotional_story_package(history)
        if story_pkg.get("story_title"):
            history["story_titles"].append(story_pkg["story_title"])

        en_story = (story_pkg.get("optional_voiceover") or "").strip()
        ur_story = (story_pkg.get("optional_voiceover_urdu") or "").strip()
        print(f"HEARTSTRINGS word counts -> EN: {len(en_story.split())}, UR: {len(ur_story.split())}")

        story_en_files = generate_voice_assets(en_story, EN_VOICE, "-6%", "-1Hz", "Heartstrings_Story_EN")

        story_ur_files = []
        if has_urdu_script(ur_story):
            story_ur_files = generate_voice_assets(ur_story, UR_VOICE, "-5%", "-1Hz", "Heartstrings_Story_UR")
        else:
            print("HEARTSTRINGS Urdu TTS skipped: optional_voiceover_urdu mein Urdu script nahi mili.")

        send_package_separately(
            "story",
            format_story_header(now_str, story_pkg),
            en_story,
            ur_story,
            story_pkg.get("scenes") or [],
            story_en_files,
            story_ur_files,
            "🇬🇧 **HEARTSTRINGS ENGLISH Optional Voiceover (.mp3) & Subtitles (.srt):**",
            "🇵🇰 **HEARTSTRINGS URDU Optional Voiceover (.mp3) & Subtitles (.srt) — (Silence + Soft Piano bhi best hai):**",
        )
        save_history(history)
        print("Channel 2 (HEARTSTRINGS STORIES) sent successfully.")
    except Exception as e:
        had_error = True
        err_msg = f"⚠️ **HEARTSTRINGS STORIES Error ({now_str}):** `{str(e)[:400]}`"
        print(err_msg)
        try:
            send_single_msg(get_webhook("story"), err_msg)
        except Exception:
            pass

    if had_error:
        raise RuntimeError("Ek ya dono content channels mein error aaya — upar logs dekhein.")
    print("Both daily content packages sent cleanly.")


if __name__ == "__main__":
    main()
