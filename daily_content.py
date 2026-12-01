import os
import re
import json
import time
import asyncio
import zipfile
import requests
import edge_tts
from datetime import datetime, timezone, timedelta
from groq import Groq

PKT = timezone(timedelta(hours=5))
TOPICS_FILE = "used_topics.json"

NON_CHAT = ("whisper", "tts", "guard", "embed", "moderation", "speech", "audio", "transcrib", "orpheus", "playai")
PREFERRED = [
    "openai/gpt-oss-120b",
    "llama-3.3-70b-versatile",
    "meta-llama/llama-4-maverick-17b-128e-instruct",
    "qwen/qwen3-32b",
    "openai/gpt-oss-20b",
]

FIXED_CHARACTER = (
    "Little Rayyan, a cheerful 6-year-old Muslim boy with soft warm olive skin, big expressive brown eyes, "
    "gentle friendly smile, neat short dark hair under a small clean white knitted topi (prayer cap), "
    "wearing a crisp clean white knee-length thobe with subtle beige collar trim and simple brown sandals, "
    "Pixar-style realistic 3D animation, warm golden sunlight, consistent face and outfit across all scenes, vertical 9:16."
)

TECH_STYLE_LOCK = (
    "Hyper-detailed realistic 3D technical cutaway cross-section illustration on a sleek dark obsidian studio background, "
    "brushed titanium and translucent glass housing, glowing cyan and warm amber energy/mechanical highlights, "
    "cinematic rim lighting, Octane Render 8k look, consistent camera distance and studio lighting across all scenes, "
    "vertical 9:16, no text, no labels, no watermark."
)

STARTER_ISLAMIC = [
    "Dua before eating food (Bismillah) and eating with the right hand",
    "Helping an elderly neighbor carry heavy grocery bags with a smile",
    "Saving water while making Wudu (ablution) — sunnah of no waste",
    "Giving water and seeds to thirsty birds outside the window",
    "Dua before sleeping and saying Alhamdulillah for the day",
    "Saying Assalamu Alaikum warmly when entering the house",
    "Sharing lunch or snacks with a friend at school",
    "Removing a sharp stone or litter from the walking path (Charity / Sadaqah)",
    "Speaking gently and respectfully to mother and father",
    "Dua when waking up in the morning with gratitude",
    "Praying Fajr on time — peaceful morning prayer mat scene",
    "Always telling the truth even when you accidentally break a cup",
    "Being kind to a stray kitten and giving it clean water",
    "Saying JazakAllah Khair when someone helps you",
    "Dua before leaving the house for school",
    "Keeping the prayer area and bedroom neat and clean (Cleanliness is half of faith)",
    "Smiling at others because a smile is charity",
    "Controlling anger by drinking water and sitting down calmly",
    "Dua when it starts raining — thanking Allah for mercy",
    "Planting a small tree sapling as continuous charity (Sadaqah Jariyah)",
    "Listening quietly and respectfully when elders are speaking",
]

STARTER_TECH = [
    "How a 5-Speed Manual Car Gearbox Changes Speed Inside",
    "How a Padlock Opens Inside When You Turn the Key",
    "How a Jet Airplane Engine Pulls Air and Creates Massive Thrust",
    "How a Car Fuel Tank Sensor Measures Exact Fuel Level",
    "How Noise-Cancelling Headphones Delete Outside Sound Waves",
    "How Wireless Phone Charging Sends Power Through Thin Air",
    "How a Mechanical Watch Keeps Perfect Time Without a Battery",
    "How Car Disc Brakes Stop a 2-Ton Vehicle in Seconds",
    "How a Submarine Sinks Underwater and Rises Back Up",
    "How an Airbag Inflates Faster Than the Blink of an Eye",
    "How a Refrigerator Removes Heat to Make Ice",
    "How a Microwave Oven Heats Food From Inside Using Waves",
    "How an Airplane Wing Lifts 400 Tons Into the Sky",
    "How Solar Panels Turn Sunlight Directly Into Electricity",
    "How a Hydraulic Crane Lifts Massive Concrete Blocks Effortlessly",
    "How a Bulletproof Vest Stops a High-Speed Bullet",
    "How Touchscreen Glass Knows Exactly Where Your Finger Touches",
    "How a Four-Stroke Petrol Engine Turns Fuel Into Motion",
    "How Wi-Fi Routers Send Data Through Solid Walls",
    "How Escalators Loop Steps Smoothly Without Stopping",
    "How Anti-Lock Brakes (ABS) Prevent Cars From Skidding on Rain",
]


def get_webhook():
    url = (os.getenv("CONTENT_WEBHOOK") or os.getenv("DISCORD_WEBHOOK") or "").strip()
    if not url:
        raise RuntimeError("CONTENT_WEBHOOK ya DISCORD_WEBHOOK secret nahi mili.")
    return url


def post_discord(text):
    url = get_webhook()
    text = (text or "").strip()
    if not text:
        return
    if len(text) <= 1900:
        requests.post(url, json={"content": text}, timeout=20)
        time.sleep(0.8)
        return
    chunks, cur = [], ""
    for line in text.split("\n"):
        if len(cur) + len(line) + 1 > 1850:
            if cur.strip():
                chunks.append(cur)
            cur = line[:1850] + "\n"
        else:
            cur += line + "\n"
    if cur.strip():
        chunks.append(cur)
    for ch in chunks:
        requests.post(url, json={"content": ch}, timeout=20)
        time.sleep(0.8)


def post_code_block(header, code_body):
    body = (code_body or "").strip()
    if not body:
        return
    full = f"{header}\n```text\n{body}\n```"
    if len(full) <= 1900:
        post_discord(full)
        return
    post_discord(header)
    cur = ""
    for line in body.split("\n"):
        if len(cur) + len(line) + 1 > 1750:
            if cur.strip():
                post_discord(f"```text\n{cur.strip()}\n```")
            cur = line[:1750] + "\n"
        else:
            cur += line + "\n"
    if cur.strip():
        post_discord(f"```text\n{cur.strip()}\n```")


def post_attachments(file_paths, caption):
    url = get_webhook()
    handles = []
    files = {}
    try:
        for i, fp in enumerate(file_paths):
            if fp and os.path.exists(fp):
                if fp.endswith(".mp3"):
                    mime = "audio/mpeg"
                elif fp.endswith(".zip"):
                    mime = "application/zip"
                else:
                    mime = "text/plain"
                fh = open(fp, "rb")
                handles.append(fh)
                files[f"file{i}"] = (os.path.basename(fp), fh, mime)
        if not files:
            return
        r = requests.post(url, data={"content": caption}, files=files, timeout=60)
        if r.status_code not in (200, 204):
            print("Attachment upload warning:", r.status_code, r.text[:200])
        time.sleep(1.0)
    finally:
        for fh in handles:
            fh.close()


def make_audio_zip(mp3_path, zip_path):
    if not mp3_path or not os.path.exists(mp3_path):
        return None
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.write(mp3_path, arcname=os.path.basename(mp3_path))
    return zip_path if os.path.exists(zip_path) else None


def fmt_srt_time(ticks):
    ms = max(0, int(ticks // 10000))
    h, rem = divmod(ms, 3600000)
    m, rem = divmod(rem, 60000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def fmt_mmss(sec):
    s = max(0, int(round(sec)))
    return f"{s // 60}:{s % 60:02d}"


def build_srt_entries(word_events, sent_events, fallback_text):
    entries = []
    if word_events:
        buf, start_t, end_t = [], 0, 0
        for ev in word_events:
            w = (ev.get("text") or "").strip()
            if not w:
                continue
            off, dur = int(ev.get("offset", 0)), int(ev.get("duration", 0))
            if not buf:
                start_t = off
            buf.append(w)
            end_t = off + dur
            if len(buf) >= 4 or w.endswith((".", "!", "?", ",", ";", ":")):
                entries.append((start_t, max(end_t, start_t + 2000000), " ".join(buf)))
                buf = []
        if buf:
            entries.append((start_t, max(end_t, start_t + 2000000), " ".join(buf)))
    elif sent_events:
        for ev in sent_events:
            txt = (ev.get("text") or "").strip()
            if not txt:
                continue
            off, dur = int(ev.get("offset", 0)), max(int(ev.get("duration", 0)), 5000000)
            words = txt.split()
            if len(words) <= 5:
                entries.append((off, off + dur, txt))
            else:
                chunks = [words[i:i + 4] for i in range(0, len(words), 4)]
                step = dur // len(chunks)
                for idx, ch in enumerate(chunks):
                    s_t = off + idx * step
                    e_t = off + dur if idx == len(chunks) - 1 else s_t + step
                    entries.append((s_t, e_t, " ".join(ch)))
    else:
        words = fallback_text.split()
        chunks = [words[i:i + 4] for i in range(0, len(words), 4)]
        t_cursor = 0
        for ch in chunks:
            dur = max(12000000, len(ch) * 4000000)
            entries.append((t_cursor, t_cursor + dur, " ".join(ch)))
            t_cursor += dur
    return entries


async def _synthesize(clean_text, voice, rate, pitch, mp3_path, srt_path):
    comm = edge_tts.Communicate(text=clean_text, voice=voice, rate=rate, pitch=pitch)
    word_events, sent_events = [], []
    with open(mp3_path, "wb") as f:
        async for chunk in comm.stream():
            ctype = chunk.get("type")
            if ctype == "audio":
                f.write(chunk["data"])
            elif ctype == "WordBoundary":
                word_events.append(chunk)
            elif ctype == "SentenceBoundary":
                sent_events.append(chunk)

    entries = build_srt_entries(word_events, sent_events, clean_text)
    with open(srt_path, "w", encoding="utf-8") as sf:
        for idx, (st, et, line) in enumerate(entries, 1):
            sf.write(f"{idx}\n{fmt_srt_time(st)} --> {fmt_srt_time(et)}\n{line}\n\n")

    dur_sec = (entries[-1][1] / 10_000_000.0) if entries else max(15.0, len(clean_text.split()) / 2.5)
    return dur_sec


def generate_audio_and_srt(text, voice, rate, pitch, mp3_path, srt_path):
    # Preserve natural punctuation (commas, dashes, question/exclamation marks) for expressive human intonation
    clean = (text or "").replace("*", "").replace("#", "")
    clean = re.sub(r"\n+", " ... ", clean)
    clean = re.sub(r"\s+", " ", clean).strip()
    if len(clean) < 10:
        return False, 0.0
    try:
        dur = asyncio.run(_synthesize(clean, voice, rate, pitch, mp3_path, srt_path))
        return True, dur
    except Exception as e:
        print("TTS/SRT error:", e)
        return False, 0.0


def parse_json_obj(raw):
    raw = re.sub(r"<think>.*?</think>", "", raw or "", flags=re.DOTALL | re.IGNORECASE).strip()
    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.IGNORECASE).strip()
    start, end = raw.find("{"), raw.rfind("}")
    if start != -1 and end != -1:
        return json.loads(raw[start:end + 1])
    raise ValueError("Valid JSON not found")


def ask_groq_json(prompt):
    key = os.getenv("GROQ_API_KEY", "").strip()
    client = Groq(api_key=key, timeout=60.0)
    models = [m.id for m in client.models.list().data if getattr(m, "active", True)]
    chat = [m for m in models if not any(k in m.lower() for k in NON_CHAT)]
    ranked = [m for m in PREFERRED if m in chat] + [m for m in sorted(chat) if m not in PREFERRED]
    last_err = None
    for m in ranked[:8]:
        try:
            r = client.chat.completions.create(
                model=m,
                messages=[
                    {"role": "system", "content": "Return ONLY valid JSON. No markdown, no extra text."},
                    {"role": "user", "content": prompt},
                ],
            )
            return parse_json_obj(r.choices[0].message.content or "")
        except Exception as e:
            last_err = e
    raise RuntimeError(f"Groq JSON fail: {last_err}")


def quality_audit_pack(draft_data, style_lock, is_tech):
    p_audit = (
        "You are a Strict Viral Video & Voiceover Script Quality Auditor.\n"
        "Review and improve this draft production JSON:\n"
        f"1. Ensure EVERY scene's image_prompt strictly includes this visual/character lock so face/style stays identical: {style_lock}\n"
        "2. Ensure EVERY scene's image_prompt ends with: 'vertical 9:16, no text, no watermark'.\n"
        "3. CRITICAL VOICE NATURALNESS RULE: Rewrite the 'voiceover' so it sounds 100% like a real human storyteller—NEVER robotic or textbook-like. "
        "Use short conversational sentences, natural rhetorical questions (?), warm emphasis (!), and dramatic micro-pauses (—) so neural TTS speaks with real human emotion and rhythm.\n"
        f"4. {'Ensure voiceover is 165-185 words so audio exceeds 60 seconds for High RPM.' if is_tech else 'Ensure voiceover is warm, heartwarming, 55-70 words across 4 scenes.'}\n"
        "5. Keep hashtags as a single space-separated string, NOT a list.\n"
        "6. Keep all original JSON keys intact and return the polished final JSON.\n\n"
        f"DRAFT JSON:\n{json.dumps(draft_data)}"
    )
    try:
        audited = ask_groq_json(p_audit)
        if isinstance(audited, dict) and audited.get("scenes") and audited.get("voiceover"):
            return audited
    except Exception as e:
        print("Audit fallback to draft:", e)
    return draft_data


def load_used_topics():
    if os.path.exists(TOPICS_FILE):
        try:
            with open(TOPICS_FILE, "r", encoding="utf-8") as f:
                d = json.load(f)
                if isinstance(d, dict):
                    return {"islamic": list(d.get("islamic", [])), "tech": list(d.get("tech", []))}
        except Exception:
            pass
    return {"islamic": [], "tech": []}


def save_used_topics(data):
    with open(TOPICS_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)


def pick_fresh_topic(category, starter_list, used_list):
    used_lower = {u.lower().strip() for u in used_list}
    for item in starter_list:
        if item.lower().strip() not in used_lower:
            return item

    avoid = "; ".join(used_list[-40:])
    if category == "islamic":
        p = (
            "Suggest 1 brand-new, heartwarming daily Islamic good habit or Sunnah etiquette for kids "
            "(NOT a story, just a practical daily habit/dua). "
            f"Do NOT repeat any of these: {avoid}. "
            'Return strict JSON: {"topic": "..."}'
        )
    else:
        p = (
            "Suggest 1 brand-new, viral High-RPM 'How It Works' 3D engineering/mechanical/everyday-tech explainer topic "
            "that looks amazing as a 3D cutaway illustration. "
            f"Do NOT repeat any of these: {avoid}. "
            'Return strict JSON: {"topic": "How ..."}'
        )
    res = ask_groq_json(p)
    return str(res.get("topic") or starter_list[0]).strip()


def compute_scene_spans(n_scenes, dur_sec, is_tech):
    total_dur = dur_sec if dur_sec > 0 else (n_scenes * 8.0)
    if n_scenes <= 1:
        return [(0.0, total_dur)]

    if is_tech and n_scenes == 7:
        weights = [0.85, 0.95, 1.05, 1.10, 1.15, 1.00, 0.90]
    elif n_scenes == 4:
        weights = [0.90, 1.05, 1.10, 0.95]
    else:
        weights = [1.0] * n_scenes

    w_sum = sum(weights)
    spans = []
    cur = 0.0
    for i, w in enumerate(weights):
        nxt = total_dur if i == len(weights) - 1 else cur + (total_dur * (w / w_sum))
        spans.append((cur, nxt))
        cur = nxt
    return spans


def send_pack(header, data, mp3_path, srt_path, zip_path, dur_sec, label, is_tech=False):
    scenes = data.get("scenes") or []
    spans = compute_scene_spans(max(1, len(scenes)), dur_sec, is_tech)

    timing_lines = []
    for i, (t1, t2) in enumerate(spans):
        timing_lines.append(f"• **Scene {i + 1}:** `{fmt_mmss(t1)} – {fmt_mmss(t2)}` ({max(0.5, t2 - t1):.1f}s)")

    # STEP 1: Overview, Cover & CapCut Clip Timings
    post_discord(
        f"{header}\n"
        f"**Title:** {data.get('title', '')}\n"
        f"🖼️ **Cover Title (Thumbnail par likhein):** `{data.get('cover_text', '')}`\n"
        f"⏱️ **Total Audio:** `{dur_sec:.1f}s` | **CapCut mein har clip ki length:**\n" + "\n".join(timing_lines)
    )

    thumb_prompt = (data.get("thumbnail_prompt") or "").strip()
    if thumb_prompt:
        post_code_block("🎨 **STEP 1 (Optional) — Cover / Thumbnail Image Prompt:**", thumb_prompt)

    # STEP 2: Scene Image Prompts + Google Flow Motion Prompts
    for idx, sc in enumerate(scenes, 1):
        t1, t2 = spans[idx - 1]
        prompt_txt = (sc.get("image_prompt") or "").strip()
        motion_prompt_txt = (sc.get("motion_prompt") or "").strip()
        motion_txt = (sc.get("capcut_note") or "").strip()
        post_discord(
            f"📌 **SCENE {idx} of {len(scenes)}** *(CapCut Timing: `{fmt_mmss(t1)} – {fmt_mmss(t2)}`)*\n"
            f"**1️⃣ Image Prompt** *(Image Generator mein paste karein)*:\n"
            f"```text\n{prompt_txt}\n```\n"
            f"**2️⃣ Google Flow Motion Prompt** *(Tasveer banne ke baad Google Flow mein paste karein)*:\n"
            f"```text\n{motion_prompt_txt}\n```\n"
            f"🎬 *CapCut Transition / SFX:* {motion_txt}"
        )

    # STEP 3: Voiceover Script, Audio ZIP + SRT + CapCut SFX
    post_code_block("🎙️ **STEP 3 — Natural Human Voiceover Script (Reference / Custom TTS ke liye):**", data.get("voiceover", ""))

    sfx_raw = data.get("sfx_checklist") or ""
    sfx_txt = ", ".join(sfx_raw) if isinstance(sfx_raw, list) else str(sfx_raw).strip()

    files = [p for p in (zip_path, mp3_path, srt_path) if p and os.path.exists(p)]
    if files:
        post_attachments(
            files,
            f"🎧 **{label} — CapCut Audio & Subtitles Pack**\n"
            f"• **ZIP (`⬇️`):** Mobile mein save kar ke extract karein (Natural Human Voiceover MP3 milegi)\n"
            f"• **SRT (`⬇️`):** CapCut → *Text → Import Captions* mein dalein\n"
            f"• **CapCut Sound FX lagayein:** `{sfx_txt}`",
        )

    # STEP 4: TikTok Upload Caption, SEO & Pinned Comment
    seo_raw = data.get("seo_keywords") or ""
    seo_txt = " | ".join(str(x).strip() for x in seo_raw if str(x).strip()) if isinstance(seo_raw, list) else str(seo_raw).strip()

    tags_raw = data.get("hashtags") or ""
    if isinstance(tags_raw, list):
        tags_txt = " ".join(str(x).strip() for x in tags_raw if str(x).strip())
    else:
        tags_txt = str(tags_raw).strip()

    caption_txt = f"{data.get('caption', '')}\n\nSearch Topics: {seo_txt}\n{tags_txt}".strip()
    pinned_txt = (data.get("pinned_comment") or "").strip()

    post_code_block("📲 **STEP 4A — TikTok Description / Caption (Upload karte waqt paste karein):**", caption_txt)
    post_code_block("💬 **STEP 4B — Pinned Comment (Post karne ke foran baad comment kar ke Pin karein):**", pinned_txt)


def main():
    now = datetime.now(PKT)
    date_str = now.strftime("%a %d %b %Y")
    tag = now.strftime("%Y-%m-%d")

    used = load_used_topics()
    islamic_topic = pick_fresh_topic("islamic", STARTER_ISLAMIC, used["islamic"])
    tech_topic = pick_fresh_topic("tech", STARTER_TECH, used["tech"])

    # 1) Islamic 4-Clip Pack (Natural Expressive Voice: en-US-AvaMultilingualNeural)
    p_islamic = (
        f"Create a heartwarming 100% ENGLISH 3D animated TikTok pack (4 simple visual teaching clips) "
        f"on this daily Islamic good habit: {islamic_topic}.\n"
        f"FIXED CHARACTER (MUST include exact visual description in EVERY scene image_prompt and thumbnail_prompt): {FIXED_CHARACTER}\n"
        "Voiceover Style Rule: Write the 'voiceover' like a warm, caring human storyteller talking to a child—use short natural phrases, "
        "gentle pauses (—), and expressive warmth so it sounds 100% human and never robotic.\n"
        "Strict Rules: No depiction of Prophets/Sahaba/Angels. No music—only natural ambient sounds. Do not invent fake Hadith.\n"
        "Return strict JSON with keys:\n"
        '{"title": "...", "cover_text": "3-4 BOLD UPPERCASE WORDS FOR TIKTOK COVER", '
        '"thumbnail_prompt": "eye-catching vertical 9:16 3D Pixar-style cover hero shot with Little Rayyan, clean space at top for title, warm sunlight, no text, no watermark", '
        '"voiceover": "55-70 words warm expressive human English narration across 4 scenes, opening with a sweet hook and ending with a heartwarming takeaway; pure spoken words only", '
        '"scenes": [{"image_prompt": "full vertical 9:16 3D Pixar-style prompt with Little Rayyan, no text, no watermark", '
        '"motion_prompt": "simple smooth camera and gentle character motion prompt for Google Flow, no text", '
        '"capcut_note": "short zoom/pan + ambient SFX"} (4 items)], '
        '"caption": "1 engaging curiosity line + 1 save/comment CTA", '
        '"seo_keywords": ["4 high-search English TikTok phrases for kids Islamic habits"], '
        '"hashtags": "#IslamicHabits #MuslimKids #DailySunnah #GoodHabits #Kindness #NoorEEman", '
        '"pinned_comment": "1 warm engaging question to pin in comments", '
        '"sfx_checklist": ["3-4 natural ambient SFX names to search in CapCut like birds chirping, gentle footsteps, water pouring"]}'
    )
    islamic_draft = ask_groq_json(p_islamic)
    islamic_data = quality_audit_pack(islamic_draft, FIXED_CHARACTER, is_tech=False)

    i_mp3, i_srt, i_zip = f"Islamic_Rayyan_{tag}.mp3", f"Islamic_Rayyan_{tag}.srt", f"Islamic_Rayyan_{tag}_Audio.zip"
    ok1, dur1 = generate_audio_and_srt(
        islamic_data.get("voiceover", ""),
        "en-US-AvaMultilingualNeural",
        "-4%",
        "+1Hz",
        i_mp3,
        i_srt,
    )
    i_zip_ready = make_audio_zip(i_mp3, i_zip) if ok1 else None

    send_pack(
        f"🕌 **DAILY PACK 1 — ISLAMIC 3D ASSISTANT ({date_str})**\nTopic: **{islamic_topic}**\n━━━━━━━━━━━━━━━━━━━━━━━━",
        islamic_data,
        i_mp3 if ok1 else None,
        i_srt if ok1 else None,
        i_zip_ready,
        dur1,
        "Islamic 3D",
        is_tech=False,
    )

    # 2) High-RPM "How It Works 3D" Pack (Natural Documentary Voice: en-US-BrianMultilingualNeural)
    p_tech = (
        f"Create a viral 100% ENGLISH 65-second TikTok / YouTube Shorts explainer pack (High-RPM Tier-1 US/UK style) on: {tech_topic}.\n"
        f"STRICT VISUAL STYLE LOCK (MUST include in EVERY scene image_prompt so all 7 scenes look like the same 3D studio): {TECH_STYLE_LOCK}\n"
        "Voiceover Style Rule: Write the 'voiceover' like an energetic, fascinating human YouTube narrator (like Kurzgesagt or Zack D. Films). "
        "Use punchy short sentences, curious questions (?), dramatic pauses (—), and strong emphasis (!) so it sounds 100% human and engaging—NEVER robotic.\n"
        "Include a strong 3-second hook + open loop at the start, a mid-video re-hook around halfway, and close the open loop at the end.\n"
        "Return strict JSON with keys:\n"
        '{"title": "...", "cover_text": "3-4 BOLD UPPERCASE WORDS FOR TIKTOK COVER", '
        '"thumbnail_prompt": "dramatic vertical 9:16 3D cutaway hero shot on dark studio background with glowing core and clean dark space at top for cover title, no text, no watermark", '
        '"voiceover": "165-185 words punchy human-sounding English narration with natural pauses and questions so audio exceeds 60s; pure spoken words only", '
        '"scenes": [{"image_prompt": "ultra-detailed realistic 3D technical cutaway cross-section on dark studio background, glowing active part, vertical 9:16, no text, no watermark", '
        '"motion_prompt": "simple smooth camera and mechanical/energy motion prompt for Google Flow, clean stable 3D cutaway, no text", '
        '"capcut_note": "e.g., Slow Zoom In + mechanical click SFX"} (7 items)], '
        '"caption": "1 punchy curiosity hook + 1 conversion CTA", '
        '"seo_keywords": ["4 high-search English TikTok/YouTube search queries"], '
        '"hashtags": "#HowItWorks #Engineering3D #TechExplained #ScienceShorts #ViralTech #PhysicsFacts", '
        '"pinned_comment": "1 curiosity-driven comment bait question to pin immediately after posting", '
        '"sfx_checklist": ["4 exact CapCut sound effect search terms like Whoosh, Mechanical Click, Electric Hum, Bass Hit"]}'
    )
    tech_draft = ask_groq_json(p_tech)
    tech_data = quality_audit_pack(tech_draft, TECH_STYLE_LOCK, is_tech=True)

    t_mp3, t_srt, t_zip = f"HowItWorks_3D_{tag}.mp3", f"HowItWorks_3D_{tag}.srt", f"HowItWorks_3D_{tag}_Audio.zip"
    ok2, dur2 = generate_audio_and_srt(
        tech_data.get("voiceover", ""),
        "en-US-BrianMultilingualNeural",
        "-2%",
        "-2Hz",
        t_mp3,
        t_srt,
    )
    t_zip_ready = make_audio_zip(t_mp3, t_zip) if ok2 else None

    send_pack(
        f"⚙️ **DAILY PACK 2 — HOW IT WORKS 3D ASSISTANT ({date_str})**\nTopic: **{tech_topic}**\n━━━━━━━━━━━━━━━━━━━━━━━━",
        tech_data,
        t_mp3 if ok2 else None,
        t_srt if ok2 else None,
        t_zip_ready,
        dur2,
        "How It Works 3D",
        is_tech=True,
    )

    if islamic_topic not in used["islamic"]:
        used["islamic"].append(islamic_topic)
    if tech_topic not in used["tech"]:
        used["tech"].append(tech_topic)
    save_used_topics(used)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        try:
            post_discord(f"⚠️ **Daily Content Error:** `{str(e)[:1500]}`")
        except Exception:
            pass
        raise
