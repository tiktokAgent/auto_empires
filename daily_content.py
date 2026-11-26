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
    "Pixar-style realistic 3D animation, soft warm sunlight, rich cinematic textures, vertical 9:16."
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
        r = requests.post(url, data={"content": caption}, files=files, timeout=45)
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


async def _synthesize(clean_text, voice, rate, mp3_path, srt_path):
    comm = edge_tts.Communicate(text=clean_text, voice=voice, rate=rate)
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


def generate_audio_and_srt(text, voice, rate, mp3_path, srt_path):
    clean = re.sub(r"\s+", " ", (text or "").replace("*", "").replace("#", "")).strip()
    if len(clean) < 10:
        return False, 0.0
    try:
        dur = asyncio.run(_synthesize(clean, voice, rate, mp3_path, srt_path))
        return True, dur
    except Exception as e:
        print("TTS/SRT error:", e)
        return False, 0.0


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
            raw = r.choices[0].message.content or ""
            raw = re.sub(r"<think>.*?</think>", "", raw, flags=re.DOTALL | re.IGNORECASE).strip()
            raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.IGNORECASE).strip()
            start, end = raw.find("{"), raw.rfind("}")
            if start != -1 and end != -1:
                return json.loads(raw[start:end + 1])
        except Exception as e:
            last_err = e
    raise RuntimeError(f"Groq JSON fail: {last_err}")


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
        role = ""
        if i < len(scenes) and scenes[i].get("story_beat"):
            role = f" — *{scenes[i]['story_beat']}*"
        timing_lines.append(f"• Scene {i + 1}: `{fmt_mmss(t1)} – {fmt_mmss(t2)}` ({max(0.5, t2 - t1):.1f}s){role}")

    retention_block = ""
    if data.get("open_loop") or data.get("mid_hook"):
        retention_block = (
            f"🪝 **3s Hook & Open Loop:** {data.get('open_loop', '')}\n"
            f"⚡ **Mid-Video Retention Hook:** {data.get('mid_hook', '')}\n"
        )

    thumb_prompt = (data.get("thumbnail_prompt") or "").strip()
    thumb_block = (
        f"🎨 **Thumbnail / Cover Image Prompt (1-Tap Copy):**\n```text\n{thumb_prompt}\n```\n"
        if thumb_prompt else ""
    )

    post_discord(
        f"{header}\n"
        f"**Title:** {data.get('title', '')}\n"
        f"🖼️ **Viral Cover Text (Thumbnail par likhein):** `{data.get('cover_text', '')}`\n"
        f"{thumb_block}"
        f"{retention_block}"
        f"⏱️ **Audio Length:** `{dur_sec:.1f}s` | **CapCut Scene Timings (Dynamic Rhythm):**\n" + "\n".join(timing_lines) + "\n\n"
        f"**Voiceover Script (1-Tap Copy):**\n```text\n{data.get('voiceover', '')}\n```"
    )

    for idx, sc in enumerate(scenes, 1):
        t1, t2 = spans[idx - 1]
        prompt_txt = (sc.get("image_prompt") or "").strip()
        motion_prompt_txt = (sc.get("motion_prompt") or "").strip()
        motion_txt = (sc.get("capcut_note") or "").strip()
        beat_txt = (sc.get("story_beat") or "").strip()
        beat_tag = f" | *{beat_txt}*" if beat_txt else ""
        post_discord(
            f"**Scene {idx} Image Prompt** *(CapCut: `{fmt_mmss(t1)}–{fmt_mmss(t2)}`{beat_tag})*:\n"
            f"```text\n{prompt_txt}\n```\n"
            f"**Scene {idx} Motion Prompt** *(Google Flow / Simple Motion Tool)*:\n"
            f"```text\n{motion_prompt_txt}\n```\n"
            f"🎬 *CapCut Effect:* {motion_txt}"
        )

    seo_raw = data.get("seo_keywords") or ""
    if isinstance(seo_raw, list):
        seo_txt = " | ".join(str(x).strip() for x in seo_raw if str(x).strip())
    else:
        seo_txt = str(seo_raw).strip()

    caption_txt = f"{data.get('caption', '')}\n\nSearch Topics: {seo_txt}\n{data.get('hashtags', '')}".strip()
    pinned_txt = (data.get("pinned_comment") or "").strip()
    sfx_raw = data.get("sfx_checklist") or ""
    sfx_txt = ", ".join(sfx_raw) if isinstance(sfx_raw, list) else str(sfx_raw).strip()

    post_discord(
        f"**TikTok Caption, SEO & Hashtags (1-Tap Copy):**\n```text\n{caption_txt}\n```\n"
        f"💬 **Pinned Comment Bait (Post ke foran baad pin karein — 1-Tap Copy):**\n```text\n{pinned_txt}\n```\n"
        f"🔊 **CapCut SFX Checklist:** `{sfx_txt}`"
    )

    files = [p for p in (zip_path, mp3_path, srt_path) if p and os.path.exists(p)]
    if files:
        post_attachments(
            files,
            f"🎙️ **{label}**\n"
            f"• **ZIP** = Easy Mobile Save (`⬇️` button se phone storage mein save karein, phir MP3 extract karein)\n"
            f"• **MP3** = Direct English Voiceover\n"
            f"• **SRT** = Ready Synced Subtitles *(CapCut → Text → Import Captions mein dalein)*",
        )


def main():
    now = datetime.now(PKT)
    date_str = now.strftime("%a %d %b %Y")
    tag = now.strftime("%Y-%m-%d")

    used = load_used_topics()
    islamic_topic = pick_fresh_topic("islamic", STARTER_ISLAMIC, used["islamic"])
    tech_topic = pick_fresh_topic("tech", STARTER_TECH, used["tech"])

    # 1) Islamic 4-Clip Pack
    p_islamic = (
        f"Create a heartwarming 100% ENGLISH 3D animated TikTok pack (NOT a long story—just 4 simple visual teaching clips) "
        f"on this daily Islamic good habit: {islamic_topic}.\n"
        f"FIXED CHARACTER (MUST include exact visual description in EVERY scene image_prompt and thumbnail_prompt): {FIXED_CHARACTER}\n"
        "Apply retention & storytelling structure: start with an emotional/curious 3s hook & open loop, build warmth across "
        "4 clear beats (Setup/Hook -> Action/Habit -> Heartwarming Moment -> Payoff/Takeaway), and close the open loop at the end.\n"
        "Strict Rules: No depiction of Prophets/Sahaba/Angels. No music—only natural ambient sounds. Do not invent fake Hadith.\n"
        "Return strict JSON with keys:\n"
        '{"title": "...", "cover_text": "3-4 BOLD UPPERCASE WORDS FOR TIKTOK COVER", '
        '"thumbnail_prompt": "eye-catching vertical 9:16 3D Pixar-style cover hero shot with Little Rayyan, clean negative space at top for title overlay, warm cinematic lighting, no text", '
        '"open_loop": "1 crisp line opening curiosity/emotion in first 3s", '
        '"mid_hook": "1 crisp mid-video line to keep viewers watching", '
        '"voiceover": "50-60 words warm simple English narration, 4 clear sentences matching 4 clips, opening with hook and ending with payoff; pure spoken words only", '
        '"scenes": [{"story_beat": "Hook/Setup or Habit or Moment or Payoff", '
        '"image_prompt": "full vertical 9:16 3D Pixar-style prompt with Little Rayyan, no text", '
        '"motion_prompt": "simple smooth camera and gentle character motion prompt for Google Flow, no text", '
        '"capcut_note": "short zoom/pan + ambient SFX"} (4 items)], '
        '"caption": "1 engaging curiosity line + 1 save/comment CTA", '
        '"seo_keywords": ["4 high-search English TikTok phrases for kids Islamic habits"], '
        '"hashtags": "6 relevant hashtags", '
        '"pinned_comment": "1 warm engaging question to pin in comments for higher engagement", '
        '"sfx_checklist": ["3-4 natural ambient SFX names to search in CapCut like birds chirping, gentle footsteps, water pouring"]}'
    )
    islamic_data = ask_groq_json(p_islamic)
    i_mp3, i_srt, i_zip = f"Islamic_Rayyan_{tag}.mp3", f"Islamic_Rayyan_{tag}.srt", f"Islamic_Rayyan_{tag}_Audio.zip"
    ok1, dur1 = generate_audio_and_srt(islamic_data.get("voiceover", ""), "en-US-AriaNeural", "-5%", i_mp3, i_srt)
    i_zip_ready = make_audio_zip(i_mp3, i_zip) if ok1 else None

    send_pack(
        f"🕌 **DAILY PACK 1 — ISLAMIC 3D CARTOON ({date_str})**\nTopic: **{islamic_topic}**\n━━━━━━━━━━━━━━━━━━━━━━━━",
        islamic_data,
        i_mp3 if ok1 else None,
        i_srt if ok1 else None,
        i_zip_ready,
        dur1,
        "Islamic 3D — ZIP + MP3 + Subtitles (SRT)",
        is_tech=False,
    )

    # 2) High-RPM "How It Works 3D" Pack
    p_tech = (
        f"Create a viral 100% ENGLISH 65-second TikTok / YouTube Shorts explainer pack (High-RPM Tier-1 US/UK style) on: {tech_topic}.\n"
        "Workflow Rule: Creator generates 7 ultra-clean 3D cutaway / X-ray STILL IMAGES first, then animates them with simple "
        "motion prompts in Google Flow / low-cost motion tools or CapCut zoom/pan.\n"
        "Apply full retention & storytelling craft:\n"
        "- Open Loop & 3s Hook: Hook viewer in first 3 seconds with a curiosity gap / hidden truth they cannot scroll past.\n"
        "- Storytelling Arc across 7 beats: (1) Hook & Setup, (2) Everyday Problem/Curiosity, (3) Core Mechanism Part 1, "
        "(4) Core Mechanism Part 2, (5) Pattern-Interrupt Detail, (6) Crucial Twist/Hidden Factor, (7) Payoff & Closing the Open Loop.\n"
        "- Mid-Video Retention Hook: Include a sharp re-hook around halfway through so retention stays high.\n"
        "- Converting Caption + SEO + Pinned Comment Bait.\n"
        "Return strict JSON with keys:\n"
        '{"title": "...", "cover_text": "3-4 BOLD UPPERCASE WORDS FOR TIKTOK COVER", '
        '"thumbnail_prompt": "dramatic vertical 9:16 3D cutaway hero shot on dark studio background with glowing core and clean dark space at top for cover title, no text, no watermark", '
        '"open_loop": "1 crisp hook + open loop statement for first 3 seconds", '
        '"mid_hook": "1 punchy mid-video retention line around 25-32s", '
        '"voiceover": "165-185 words crisp punchy English narration starting with strong 3-second hook, including mid-video re-hook, and closing the open loop at the end so audio exceeds 60s; pure spoken words only", '
        '"scenes": [{"story_beat": "short beat label", '
        '"image_prompt": "ultra-detailed realistic 3D technical cutaway cross-section on dark studio background, glowing active part, vertical 9:16, no text, no watermark", '
        '"motion_prompt": "simple smooth camera and mechanical/energy motion prompt for Google Flow, clean stable 3D cutaway, no text", '
        '"capcut_note": "e.g., Slow Zoom In 100%->118% + mechanical click SFX"} (7 items)], '
        '"caption": "1 punchy curiosity hook + 1 conversion CTA", '
        '"seo_keywords": ["4 high-search English TikTok/YouTube search queries"], '
        '"hashtags": "6 high-RPM hashtags", '
        '"pinned_comment": "1 curiosity-driven comment bait question to pin immediately after posting", '
        '"sfx_checklist": ["4 exact CapCut sound effect search terms like Whoosh, Mechanical Click, Electric Hum, Bass Hit"]}'
    )
    tech_data = ask_groq_json(p_tech)
    t_mp3, t_srt, t_zip = f"HowItWorks_3D_{tag}.mp3", f"HowItWorks_3D_{tag}.srt", f"HowItWorks_3D_{tag}_Audio.zip"
    ok2, dur2 = generate_audio_and_srt(tech_data.get("voiceover", ""), "en-US-AndrewNeural", "+0%", t_mp3, t_srt)
    t_zip_ready = make_audio_zip(t_mp3, t_zip) if ok2 else None

    send_pack(
        f"⚙️ **DAILY PACK 2 — HOW IT WORKS 3D / HIGH-RPM ({date_str})**\nTopic: **{tech_topic}**\n━━━━━━━━━━━━━━━━━━━━━━━━",
        tech_data,
        t_mp3 if ok2 else None,
        t_srt if ok2 else None,
        t_zip_ready,
        dur2,
        "How It Works 3D — ZIP + MP3 + Subtitles (SRT)",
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
