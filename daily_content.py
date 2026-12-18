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

NON_CHAT = ("whisper", "tts", "guard", "embed", "moderation", "speech", "audio", "transcrib", "orpheus", "playai")
PREFERRED = [
    "openai/gpt-oss-120b",
    "llama-3.3-70b-versatile",
    "meta-llama/llama-4-maverick-17b-128e-instruct",
    "qwen/qwen3-32b",
    "openai/gpt-oss-20b",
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
    valid_files = [p for p in (files_list or []) if p and os.path.exists(p)]
    if not valid_files:
        return
    opened = []
    try:
        multipart = {}
        for idx, fpath in enumerate(valid_files):
            fh = open(fpath, "rb")
            opened.append(fh)
            mime = "audio/mpeg" if fpath.endswith(".mp3") else "text/plain"
            multipart[f"files[{idx}]"] = (os.path.basename(fpath), fh, mime)
        for _ in range(3):
            r = requests.post(url, data={"content": label}, files=multipart, timeout=45)
            if r.status_code == 429:
                time.sleep(3.0)
                continue
            if r.status_code not in (200, 204):
                print("Media upload warning:", r.status_code, r.text[:250])
            break
    finally:
        for fh in opened:
            fh.close()
    time.sleep(1.0)


def send_package_separately(channel_type, header_text, voiceover_text, scenes, files_list, audio_label):
    url = get_webhook(channel_type)

    # 1. Summary Header (Title, Hooks, SFX, CapCut Tips, Captions, Bilibili Info)
    send_single_msg(url, header_text)

    # 2. Pure Copyable Voiceover Script (separate message, zero extra labels inside)
    vo = clean_prompt(voiceover_text)
    if vo:
        send_single_msg(url, "📜 **Voiceover Script ↓ (neeche wala sirf script hai, seedha copy karein):**")
        send_single_msg(url, vo)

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

    # 4. MP3 & SRT attachments
    send_files(url, files_list, audio_label)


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
    if start != -1 and end != -1:
        return json.loads(raw[start:end + 1])
    raise ValueError("Valid JSON not found")


def discover_gemini_models(key):
    preferred = ["gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-2.5-pro", "gemini-2.0-flash"]
    try:
        r = requests.get(
            "[https://generativelanguage.googleapis.com/v1beta/models](https://generativelanguage.googleapis.com/v1beta/models)",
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


def ask_ai_json(prompt):
    errors = []
    key = os.getenv("GROQ_API_KEY", "").strip()
    if key:
        try:
            client = Groq(api_key=key, timeout=65.0)
            models = [m.id for m in client.models.list().data if getattr(m, "active", True)]
            chat = [m for m in models if not any(k in m.lower() for k in NON_CHAT)]
            ranked = [m for m in PREFERRED if m in chat] + [m for m in sorted(chat) if m not in PREFERRED]
            for m in ranked[:6]:
                try:
                    r = client.chat.completions.create(
                        model=m,
                        temperature=0.82,
                        messages=[
                            {"role": "system", "content": "Return ONLY valid JSON. No markdown fences or extra prose."},
                            {"role": "user", "content": prompt},
                        ],
                    )
                    return parse_json_obj(r.choices[0].message.content or "")
                except Exception as e:
                    errors.append(f"Groq/{m}: {str(e)[:80]}")
        except Exception as e:
            errors.append(f"GroqList: {str(e)[:80]}")

    g_key = os.getenv("GEMINI_API_KEY", "").strip()
    if g_key:
        for model in discover_gemini_models(g_key):
            try:
                url = f"[https://generativelanguage.googleapis.com/v1beta/models/](https://generativelanguage.googleapis.com/v1beta/models/){model}:generateContent"
                body = {
                    "contents": [{"parts": [{"text": "Return ONLY valid JSON.\n\n" + prompt}]}],
                    "generationConfig": {"temperature": 0.82, "responseMimeType": "application/json"},
                }
                r = requests.post(url, json=body, headers={"x-goog-api-key": g_key}, timeout=55)
                if r.status_code == 200:
                    parts = r.json()["candidates"][0]["content"]["parts"]
                    txt = "\n".join(p.get("text", "") for p in parts if p.get("text")).strip()
                    if txt:
                        return parse_json_obj(txt)
                else:
                    errors.append(f"Gemini/{model}: HTTP {r.status_code}")
            except Exception as e:
                errors.append(f"Gemini/{model}: {str(e)[:80]}")

    raise RuntimeError("AI keys fail ho gayin: " + " | ".join(errors[:5]))


def _srt_ts(sec):
    ms = int(round(max(0.0, sec) * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


async def _synth_async(text, voice, rate, pitch, mp3_path, srt_path):
    comm = edge_tts.Communicate(text, voice=voice, rate=rate, pitch=pitch)
    words = []
    with open(mp3_path, "wb") as af:
        async for chunk in comm.stream():
            ctype = chunk.get("type")
            if ctype == "audio":
                af.write(chunk["data"])
            elif ctype in ("WordBoundary", "SentenceBoundary"):
                start_s = float(chunk.get("offset", 0)) / 10_000_000.0
                dur_s = float(chunk.get("duration", 0)) / 10_000_000.0
                wtxt = (chunk.get("text") or "").strip()
                if wtxt:
                    words.append((start_s, start_s + max(dur_s, 0.25), wtxt))

    srt_lines = []
    if words:
        idx = 1
        for i in range(0, len(words), 4):
            grp = words[i:i + 4]
            srt_lines.append(f"{idx}\n{_srt_ts(grp[0][0])} --> {_srt_ts(grp[-1][1])}\n{' '.join(x[2] for x in grp)}\n")
            idx += 1
    else:
        srt_lines.append(f"1\n00:00:00,000 --> 00:00:35,000\n{text}\n")

    with open(srt_path, "w", encoding="utf-8") as sf:
        sf.write("\n".join(srt_lines))


def generate_voice_assets(script_text, voice, rate, pitch, prefix):
    if not HAS_EDGE_TTS or not (script_text or "").strip():
        return []
    mp3_path = f"{prefix}_voice.mp3"
    srt_path = f"{prefix}_captions.srt"
    try:
        asyncio.run(_synth_async(script_text.strip(), voice, rate, pitch, mp3_path, srt_path))
        return [mp3_path, srt_path]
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
            "Resolve that cliffhanger immediately in 0-2s, deliver the inspiring conclusion, and loop smoothly back to line 1."
        )
        part_tag = "Part 2 of 2 (Finale)"
    elif run_num % 3 == 1:
        series_instruction = (
            "THIS IS PART 1 OF A 2-PART CLIFFHANGER SERIES!\n"
            "Build suspense around a true Prophet/Animal miracle or Islamic historical mystery, ending at 32-35s with a gripping cliffhanger ('Part 2 is pinned on profile')."
        )
        part_tag = "Part 1 of 2 (Cliffhanger)"
    else:
        series_instruction = (
            "STANDALONE COMPLETE EPISODE (35s): Open with a 'Spot the Miracle / Quiz' hook in 0-2s and loop back into line 1."
        )
        part_tag = "Standalone Complete"

    prompt = f"""
You are an elite viral documentary & storytelling director for 'NOOR-e-Eman'.
UNIVERSAL FAMILY APPEAL: Captivate BOTH kids (8-14) and adults (18-65) like an IMAX National Geographic documentary.
STRICT RULE: NEVER depict Prophets or Sahaba faces (use nature, wildlife, cosmic/ocean wonders, distant silhouettes, symbolic objects).

SERIES MODE: {series_instruction}

4 ALL-AGE CATEGORIES:
1. True Animal & Prophet Miracles (Cave Thawr spider & dove, Sulaiman's Hoopoe, Yunus & the whale, Ashab al-Kahf's dog).
2. Quran & Science / Cosmic Wonders (two seas not mixing, ants talking, iron from space, mountains as pegs).
3. True Islamic History & Justice Twists (Caliph in court, Saladin & lost child, Uthman's well).
4. Amazing Sunnah Habits & Brain Science.

PROMPT RULES:
- IMAGE PROMPTS (45-65 words EACH): Exact foreground textures, midground action, epic background, volumetric lighting, 35mm anamorphic lens, f/1.8 depth of field, 8K ultra-photorealistic IMAX film still, vertical 9:16, no Prophet/Sahaba faces, no text, no watermark.
- MOTION PROMPTS (25-40 words EACH): Smooth camera motion + realistic environmental/wildlife physics, 24fps cinematic motion, no distortion.
- BILIBILI FIELDS: Title max 75 characters, NO emojis in bilibili_title or bilibili_description.

Avoid past topics: {avoid}

Return strict JSON:
{{
  "series_status": "{part_tag}",
  "category": "Wildlife Miracle / Quran & Science / History Twist / Sunnah Science",
  "topic_title": "Catchy all-age title",
  "cliffhanger_summary": "If Part 1, exact cliffhanger for tomorrow; else empty string",
  "silent_scroll_hook_en": "Bold English 0-2s hook (6-8 words)",
  "silent_scroll_hook_urdu": "Emotional Urdu/Roman-Urdu hook",
  "voiceover_script": "Full 35-second gripping English narration (75-85 words)",
  "pinned_comment_question": "High-reply question to pin in comments",
  "asmr_sfx_cues": "Exact sound effects timeline",
  "scenes": [
    {{"sec": "0-7s", "image_prompt": "45-65 word prompt", "motion_prompt": "25-40 word prompt", "capcut_edit": "1-line tip"}},
    {{"sec": "7-14s", "image_prompt": "...", "motion_prompt": "...", "capcut_edit": "..."}},
    {{"sec": "14-21s", "image_prompt": "...", "motion_prompt": "...", "capcut_edit": "..."}},
    {{"sec": "21-28s", "image_prompt": "...", "motion_prompt": "...", "capcut_edit": "..."}},
    {{"sec": "28-35s", "image_prompt": "...", "motion_prompt": "...", "capcut_edit": "..."}}
  ],
  "caption_en_and_urdu": "Viral English caption + Urdu emotional line + 6 hashtags",
  "bilibili_title": "Plain English title under 75 chars with ZERO emojis",
  "bilibili_description": "Plain text description with ZERO emojis"
}}
"""
    return ask_ai_json(prompt)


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
You are a master visual storyteller creating a 20-second DIALOGUE-FREE (language-less, global appeal) emotional short for 'HEARTSTRINGS STORIES'.
This video must hit the heart of viewers in EVERY country (YouTube Shorts, TikTok, Instagram Reels, AND Bilibili) with zero spoken dialogue needed.

{first_seed}

STRICT STORY & VISUAL FORMULAS:
1. S.T.E.P. Structure:
   - S (Situation + 0-3s Hook): Immediate visual tension/heartbreak in the very first frame.
   - T (Trigger): One quiet emotional detail that changes the character's heart.
   - E (Effort): Painful, determined sacrifice or silent struggle.
   - P (Payoff / Emotional Twist): An unforgettable heartwarming twist that brings tears of joy.
2. F.R.A.M. Scene Formula (10 fast-paced scenes, ~2 seconds each for 20s total):
   - Focus Point + Real Setting + Action Before Freeze (capture the instant RIGHT BEFORE the movement happens so video AI animates smoothly!) + Mood Capture.
3. CHARACTER CONSISTENCY: Define exact clothes, hair, and colors in Scene 1 and repeat them briefly in every scene so the characters look identical across all 10 shots.
4. IMAGE PROMPTS (45-60 words EACH): Warm cinematic 3D Pixar-meets-feature-film realism, expressive eyes, natural lighting, shallow depth of field, vertical 9:16, no text, no watermark, no dialogue bubbles.
5. MOTION PROMPTS (22-35 words EACH): Subtle realistic human movement, tears/wind/dust physics, smooth 24fps camera push/pan, zero distortion.
6. BILIBILI FIELDS: Title max 75 characters, ZERO emojis in bilibili_title or bilibili_description.

Avoid past titles: {avoid}

Return strict JSON:
{{
  "story_title": "Emotional short title",
  "step_summary": "S: ... | T: ... | E: ... | P: ...",
  "character_lock": "Exact visual description of the 2 main characters (clothes, age, colors) for consistency",
  "onscreen_end_question": "Short emotional question for viewers to comment (e.g., Who would you sacrifice everything for?)",
  "music_and_sfx": "Soft piano/strings timeline + natural ambient SFX",
  "optional_voiceover": "Short optional 20-second poetic narrator lines (40-50 words) — user can also keep video completely silent with music",
  "scenes": [
    {{"sec": "0-2s", "image_prompt": "45-60 word F.R.A.M. prompt", "motion_prompt": "22-35 word motion prompt", "capcut_edit": "1-line cut/SFX tip"}},
    {{"sec": "2-4s", "image_prompt": "...", "motion_prompt": "...", "capcut_edit": "..."}},
    {{"sec": "4-6s", "image_prompt": "...", "motion_prompt": "...", "capcut_edit": "..."}},
    {{"sec": "6-8s", "image_prompt": "...", "motion_prompt": "...", "capcut_edit": "..."}},
    {{"sec": "8-10s", "image_prompt": "...", "motion_prompt": "...", "capcut_edit": "..."}},
    {{"sec": "10-12s", "image_prompt": "...", "motion_prompt": "...", "capcut_edit": "..."}},
    {{"sec": "12-14s", "image_prompt": "...", "motion_prompt": "...", "capcut_edit": "..."}},
    {{"sec": "14-16s", "image_prompt": "...", "motion_prompt": "...", "capcut_edit": "..."}},
    {{"sec": "16-18s", "image_prompt": "...", "motion_prompt": "...", "capcut_edit": "..."}},
    {{"sec": "18-20s", "image_prompt": "...", "motion_prompt": "...", "capcut_edit": "..."}}
  ],
  "caption_and_hashtags": "Heart-touching caption + 6 hashtags",
  "bilibili_title": "Plain English title under 75 chars with ZERO emojis",
  "bilibili_description": "Plain text description with ZERO emojis"
}}
"""
    return ask_ai_json(prompt)


def format_islamic_header(now_str, pkg):
    tips = "\n".join(
        f"• Scene {i} ({sc.get('sec', '')}): {sc.get('capcut_edit', '')}"
        for i, sc in enumerate(pkg.get("scenes") or [], 1)
    )
    return (
        f"🕌 **CHANNEL 1: NOOR-e-Eman ({pkg.get('series_status', 'All-Age Epic')}) — {now_str}**\n"
        f"🏷️ **Category:** `{pkg.get('category', '')}` | 📌 **Topic:** `{pkg.get('topic_title', '')}`\n"
        f"🪝 **0-2s English Hook:** {pkg.get('silent_scroll_hook_en', '')}\n"
        f"🇵🇰 **0-2s Urdu Hook:** {pkg.get('silent_scroll_hook_urdu', '')}\n"
        f"💬 **Pinned Comment:** {pkg.get('pinned_comment_question', '')}\n"
        f"🔊 **SFX:** {pkg.get('asmr_sfx_cues', '')}\n\n"
        f"✂️ **CapCut Edit Tips:**\n{tips}\n\n"
        f"📲 **YT/TikTok Caption:** {pkg.get('caption_en_and_urdu', '')}\n\n"
        f"📺 **Bilibili Title (No Emoji):** {pkg.get('bilibili_title', '')}\n"
        f"📝 **Bilibili Desc (No Emoji):** {pkg.get('bilibili_description', '')}\n\n"
        f"👇 *Neeche har Image Prompt aur Motion Prompt **alag صاف message** mein hai — mobile par 1-tap se sirf wohi ek prompt copy karein!*"
    )


def format_story_header(now_str, pkg):
    tips = "\n".join(
        f"• Scene {i} ({sc.get('sec', '')}): {sc.get('capcut_edit', '')}"
        for i, sc in enumerate(pkg.get("scenes") or [], 1)
    )
    return (
        f"❤️ **CHANNEL 2: HEARTSTRINGS STORIES (Dialogue-Free Emotional Short) — {now_str}**\n"
        f"🎬 **Title:** `{pkg.get('story_title', '')}`\n"
        f"🧩 **S.T.E.P.:** {pkg.get('step_summary', '')}\n"
        f"👤 **Character Lock:** {pkg.get('character_lock', '')}\n"
        f"💬 **End Screen / Pinned Question:** {pkg.get('onscreen_end_question', '')}\n"
        f"🎹 **Music & SFX:** {pkg.get('music_and_sfx', '')}\n\n"
        f"✂️ **CapCut Fast-Cut Tips (1.5–2s/scene):**\n{tips}\n\n"
        f"📲 **YT/TikTok Caption:** {pkg.get('caption_and_hashtags', '')}\n\n"
        f"📺 **Bilibili Title (No Emoji):** {pkg.get('bilibili_title', '')}\n"
        f"📝 **Bilibili Desc (No Emoji):** {pkg.get('bilibili_description', '')}\n\n"
        f"👇 *Neeche har Image Prompt aur Motion Prompt **alag صاف message** mein hai — mobile par 1-tap se sirf wohi ek prompt copy karein!*"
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

        islamic_files = generate_voice_assets(
            islamic_pkg.get("voiceover_script", ""),
            "en-US-AndrewMultilingualNeural", "-4%", "-2Hz", "NOOR_e_Eman",
        )
        send_package_separately(
            "islamic",
            format_islamic_header(now_str, islamic_pkg),
            islamic_pkg.get("voiceover_script", ""),
            islamic_pkg.get("scenes") or [],
            islamic_files,
            "🎙️ **NOOR-e-Eman Voiceover (.mp3) & CapCut Subtitles (.srt):**",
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

        story_files = generate_voice_assets(
            story_pkg.get("optional_voiceover", ""),
            "en-US-AndrewMultilingualNeural", "-6%", "-1Hz", "Heartstrings_Story",
        )
        send_package_separately(
            "story",
            format_story_header(now_str, story_pkg),
            story_pkg.get("optional_voiceover", ""),
            story_pkg.get("scenes") or [],
            story_files,
            "🎙️ **Optional Narrator Voiceover (.mp3) & Subtitles (.srt) — (Silence + Soft Piano bhi best hai):**",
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
