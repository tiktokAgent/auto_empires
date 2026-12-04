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


def get_webhook():
    url = (os.getenv("CONTENT_WEBHOOK") or os.getenv("DISCORD_WEBHOOK_URL") or "").strip()
    if not url:
        raise RuntimeError("CONTENT_WEBHOOK ya DISCORD_WEBHOOK_URL secret missing hai!")
    return url


def split_chunks(text, limit=1850):
    chunks, cur = [], ""
    for line in (text or "").split("\n"):
        while len(line) > limit:
            if cur.strip():
                chunks.append(cur)
                cur = ""
            chunks.append(line[:limit])
            line = line[limit:]
        if len(cur) + len(line) + 1 > limit:
            if cur.strip():
                chunks.append(cur)
            cur = line + "\n"
        else:
            cur += line + "\n"
    if cur.strip():
        chunks.append(cur)
    return chunks


def post_discord(text, files_list=None):
    url = get_webhook()
    for ch in split_chunks(text):
        for _ in range(3):
            r = requests.post(url, json={"content": ch}, timeout=25)
            if r.status_code == 429:
                wait = 2.0
                try:
                    wait = float(r.json().get("retry_after", 2.0))
                except Exception:
                    pass
                time.sleep(min(wait, 10.0) + 0.5)
                continue
            if r.status_code not in (200, 204):
                print("Discord warning:", r.status_code, r.text[:200])
            break
        time.sleep(0.8)

    valid_files = [p for p in (files_list or []) if p and os.path.exists(p)]
    if valid_files:
        opened = []
        try:
            multipart = {}
            for idx, fpath in enumerate(valid_files):
                fh = open(fpath, "rb")
                opened.append(fh)
                mime = "audio/mpeg" if fpath.endswith(".mp3") else "text/plain"
                multipart[f"files[{idx}]"] = (os.path.basename(fpath), fh, mime)
            r = requests.post(
                url,
                data={"content": "🎙️ **Ready-to-Use Voiceover (.mp3) & CapCut Subtitles (.srt) Attached:**"},
                files=multipart,
                timeout=45,
            )
            if r.status_code not in (200, 204):
                print("Media upload warning:", r.status_code, r.text[:200])
        finally:
            for fh in opened:
                fh.close()
        time.sleep(0.8)


def load_history():
    if os.path.exists(HISTORY_FILE):
        try:
            with open(HISTORY_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    data.setdefault("islamic_topics", [])
                    data.setdefault("mystery_titles", [])
                    data.setdefault("pending_islamic_part2", None)
                    data.setdefault("pending_mystery_part2", None)
                    data.setdefault("run_count", 0)
                    return data
        except Exception:
            pass
    return {
        "islamic_topics": [],
        "mystery_titles": [],
        "pending_islamic_part2": None,
        "pending_mystery_part2": None,
        "run_count": 0,
    }


def save_history(data):
    data["islamic_topics"] = data.get("islamic_topics", [])[-80:]
    data["mystery_titles"] = data.get("mystery_titles", [])[-80:]
    with open(HISTORY_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)


def parse_json_obj(raw):
    raw = re.sub(r"<think>.*?</think>", "", raw or "", flags=re.DOTALL | re.IGNORECASE).strip()
    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.IGNORECASE).strip()
    start, end = raw.find("{"), raw.rfind("}")
    if start != -1 and end != -1:
        return json.loads(raw[start:end + 1])
    raise ValueError("Valid JSON not found")


def ask_ai_json(prompt):
    key = os.getenv("GROQ_API_KEY", "").strip()
    if key:
        client = Groq(api_key=key, timeout=65.0)
        models = [m.id for m in client.models.list().data if getattr(m, "active", True)]
        chat = [m for m in models if not any(k in m.lower() for k in NON_CHAT)]
        ranked = [m for m in PREFERRED if m in chat] + [m for m in sorted(chat) if m not in PREFERRED]
        for m in ranked[:6]:
            try:
                r = client.chat.completions.create(
                    model=m,
                    temperature=0.85,
                    messages=[
                        {"role": "system", "content": "Return ONLY valid JSON. No markdown fences or extra prose."},
                        {"role": "user", "content": prompt},
                    ],
                )
                return parse_json_obj(r.choices[0].message.content or "")
            except Exception as e:
                print(f"Groq {m} skip:", e)

    g_key = os.getenv("GEMINI_API_KEY", "").strip()
    if g_key:
        url = "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent"
        body = {
            "contents": [{"parts": [{"text": "Return ONLY valid JSON.\n\n" + prompt}]}],
            "generationConfig": {"temperature": 0.85, "responseMimeType": "application/json"},
        }
        r = requests.post(url, json=body, headers={"x-goog-api-key": g_key}, timeout=50)
        if r.status_code == 200:
            txt = r.json()["candidates"][0]["content"]["parts"][0]["text"]
            return parse_json_obj(txt)

    raise RuntimeError("GROQ_API_KEY aur GEMINI_API_KEY dono fail ho gayin.")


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
            st = grp[0][0]
            en = grp[-1][1]
            phrase = " ".join(x[2] for x in grp)
            srt_lines.append(f"{idx}\n{_srt_ts(st)} --> {_srt_ts(en)}\n{phrase}\n")
            idx += 1
    else:
        srt_lines.append(f"1\n00:00:00,000 --> 00:00:35,000\n{text}\n")

    with open(srt_path, "w", encoding="utf-8") as sf:
        sf.write("\n".join(srt_lines))


def generate_voice_assets(script_text, voice, rate, pitch, prefix):
    if not HAS_EDGE_TTS or not script_text.strip():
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
            f"THIS IS PART 2 (CONCLUSION) OF A 2-PART VIRAL SERIES!\n"
            f"Previous Part 1 Title: '{pending_p2.get('title')}'\n"
            f"Part 1 Cliffhanger Ending: '{pending_p2.get('cliffhanger')}'\n"
            "Open immediately resolving that exact cliffhanger in 0-2s, deliver the awe-inspiring conclusion, and loop smoothly back to sentence 1."
        )
        part_tag = "Part 2 of 2 (Finale)"
    elif run_num % 3 == 1:
        series_instruction = (
            "THIS IS PART 1 OF A 2-PART CLIFFHANGER SERIES!\n"
            "Build massive suspense around a true Prophet/Animal miracle or Islamic historical mystery, and stop right at the peak turning point at 32-35s with a gripping cliffhanger hook ('Part 2 is already pinned on profile')."
        )
        part_tag = "Part 1 of 2 (Cliffhanger)"
    else:
        series_instruction = (
            "STANDALONE COMPLETE EPISODE (35s): Open with a 'Spot the Miracle / Quiz' hook in 0-2s and close with a seamless loop back into sentence 1."
        )
        part_tag = "Standalone Complete"

    prompt = f"""
You are an elite viral documentary & storytelling director for 'NOOR-e-Eman'.
UNIVERSAL FAMILY APPEAL RULE: Must captivate BOTH kids (8-14) AND adults (18-65) simultaneously like an IMAX National Geographic + epic historical parable.
NO baby cartoons, NO toddler characters, and NEVER depict Prophets or Sahaba faces (use nature, wildlife, cosmic/ocean wonders, ancient caravans, distant silhouettes, or symbolic objects).

SERIES MODE: {series_instruction}

4 ALL-AGE CATEGORIES:
1. True Animal & Prophet Miracles (Cave Thawr spider & dove, Sulaiman's Hoopoe, Yunus & the giant whale, Ashab al-Kahf's loyal dog).
2. Quran & Science / Cosmic Wonders (two oceans meeting without mixing, ants communicating, iron from space, mountains as pegs).
3. Gripping True Islamic History & Justice Twists (Caliph judged in his own court, Saladin & the lost child, Uthman's eternal well).
4. Amazing Sunnah Habits & Brain Science.

PROMPT & RETENTION RULES:
- 0.0-2.0s Quiz / Miracle Hook: Start with a jaw-dropping question or impossible fact.
- Dual-Language Support: Provide English AND Urdu/Roman-Urdu on-screen hook + captions.
- Pinned Comment Question: Include an engaging question to pin in comments to boost replies.
- ULTRA-DETAILED IMAGE PROMPTS (45-65 words EACH): Exact foreground textures, midground action, epic background, volumetric lighting, 35mm anamorphic lens, f/1.8 depth of field, 8K ultra-photorealistic IMAX film still, vertical 9:16, no Prophet/Sahaba faces, no text, no watermark.
- DEDICATED MOTION PROMPTS (25-40 words EACH): Smooth camera motion + realistic environmental/wildlife physics, 24fps cinematic motion, no distortion.

Avoid past topics: {avoid}

Return strict JSON:
{{
  "series_status": "{part_tag}",
  "category": "Wildlife Miracle / Quran & Science / History Twist / Sunnah Science",
  "topic_title": "Catchy all-age title",
  "cliffhanger_summary": "If Part 1, exact cliffhanger summary for tomorrow's Part 2; otherwise empty string",
  "silent_scroll_hook_en": "Bold English frame-1 hook (6-8 words)",
  "silent_scroll_hook_urdu": "Emotional Urdu/Roman-Urdu hook for Pakistani/desi viewers",
  "voiceover_script": "Full 35-second gripping English narration (75-85 words)",
  "pinned_comment_question": "High-reply question to pin in comments",
  "asmr_sfx_cues": "Exact sound effects timeline",
  "scenes": [
    {{
      "sec": "0-7s",
      "image_prompt": "45-65 word ultra-detailed 8K photorealistic IMAX film still prompt, vertical 9:16, no text, no watermark",
      "motion_prompt": "25-40 word smooth camera + natural environmental/wildlife motion prompt",
      "capcut_edit": "1-line CapCut transition/SFX tip"
    }},
    {{"sec": "7-14s", "image_prompt": "...", "motion_prompt": "...", "capcut_edit": "..."}},
    {{"sec": "14-21s", "image_prompt": "...", "motion_prompt": "...", "capcut_edit": "..."}},
    {{"sec": "21-28s", "image_prompt": "...", "motion_prompt": "...", "capcut_edit": "..."}},
    {{"sec": "28-35s", "image_prompt": "...", "motion_prompt": "...", "capcut_edit": "..."}}
  ],
  "caption_en_and_urdu": "Viral English caption + Urdu emotional line + 6 hashtags"
}}
"""
    return ask_ai_json(prompt)


def build_mystery_package(history):
    past_titles = history.get("mystery_titles", [])
    avoid = ", ".join(past_titles[-25:]) if past_titles else "None yet"
    prompt = f"""
You are a Hollywood Neo-Noir thriller showrunner creating a 45-second mini-movie for 'THE MIDNIGHT ARCHIVE'.
RETENTION & PROMPT RULES:
1. 0.0-2.5s Impossible Mystery Hook + 6-9 word Silent-Scroll Hook Text.
2. Escalation & Jaw-Dropping Twist (36-45s) that loops directly back into sentence 1.
3. Pinned Comment Debate Question to trigger comments.
4. ULTRA-DETAILED IMAGE PROMPTS (45-65 words EACH): Specific noir subject/object, rich surface textures (rain droplets, 35mm film grain, rusted iron, neon/amber reflections), chiaroscuro lighting, volumetric fog, anamorphic flare, 8K photorealistic, vertical 9:16, no text, no watermark.
5. DEDICATED MOTION PROMPTS (25-40 words EACH): Smooth camera movement + falling rain, swirling mist, flickering light, 24fps cinematic motion, no distortion.

Avoid past episode titles: {avoid}

Return strict JSON:
{{
  "episode_title": "ALL CAPS THRILLER TITLE",
  "silent_scroll_hook": "Bold frame-1 text overlay",
  "voiceover_script": "Full 45-second gripping thriller narration (100-115 words) ending with a twist that loops into line 1",
  "pinned_comment_question": "Intriguing mystery question to pin in comments",
  "sound_design": "Heartbeat, rain, clock tick, cinematic boom cues",
  "scenes": [
    {{
      "sec": "0-7s",
      "image_prompt": "45-65 word ultra-detailed 35mm Hollywood neo-noir film still prompt, vertical 9:16, no text, no watermark",
      "motion_prompt": "25-40 word smooth camera + atmospheric motion prompt",
      "capcut_edit": "1-line CapCut zoom/SFX tip"
    }},
    {{"sec": "7-15s", "image_prompt": "...", "motion_prompt": "...", "capcut_edit": "..."}},
    {{"sec": "15-23s", "image_prompt": "...", "motion_prompt": "...", "capcut_edit": "..."}},
    {{"sec": "23-31s", "image_prompt": "...", "motion_prompt": "...", "capcut_edit": "..."}},
    {{"sec": "31-38s", "image_prompt": "...", "motion_prompt": "...", "capcut_edit": "..."}},
    {{"sec": "38-45s", "image_prompt": "...", "motion_prompt": "...", "capcut_edit": "..."}}
  ],
  "caption_and_hashtags": "Suspenseful caption + 6 hashtags"
}}
"""
    return ask_ai_json(prompt)


def format_islamic_msg(now_str, pkg):
    lines = [
        f"🕌 **CHANNEL 1: NOOR-e-Eman ({pkg.get('series_status', 'All-Age Epic')}) — {now_str}**",
        f"🏷️ **Category:** `{pkg.get('category', '')}` | 📌 **Topic:** `{pkg.get('topic_title', '')}`",
        f"🪝 **0-2s English Hook:** `{pkg.get('silent_scroll_hook_en', '')}`",
        f"🇵🇰 **0-2s Urdu Hook:** `{pkg.get('silent_scroll_hook_urdu', '')}`",
        f"💬 **Pinned Comment (For Replies):** `{pkg.get('pinned_comment_question', '')}`",
        f"🔊 **SFX & Atmosphere:** {pkg.get('asmr_sfx_cues', '')}",
        f"\n📜 **Voiceover Script:**\n> {pkg.get('voiceover_script', '')}\n",
        "🎨 **5 Ultra-Detailed IMAX Scenes (Image + Motion Prompts):**",
    ]
    for idx, sc in enumerate(pkg.get("scenes") or [], 1):
        lines.append(
            f"**━━ Scene {idx} ({sc.get('sec', '')}) ━━**\n"
            f"🖼️ **Image Prompt:**\n```text\n{sc.get('image_prompt', '')}\n```\n"
            f"🎥 **Motion Prompt:**\n```text\n{sc.get('motion_prompt', '')}\n```\n"
            f"✂️ *CapCut:* {sc.get('capcut_edit', '')}"
        )
    lines.append(f"\n📲 **Caption (EN + Urdu):** {pkg.get('caption_en_and_urdu', '')}")
    return "\n".join(lines)


def format_mystery_msg(now_str, pkg):
    lines = [
        f"🎬 **CHANNEL 2: THE MIDNIGHT ARCHIVE (Neo-Noir Thriller) — {now_str}**",
        f"🎞️ **Episode:** `{pkg.get('episode_title', '')}`",
        f"🪝 **0-2s On-Screen Hook:** `{pkg.get('silent_scroll_hook', '')}`",
        f"💬 **Pinned Comment (For Replies):** `{pkg.get('pinned_comment_question', '')}`",
        f"🔊 **Thriller SFX:** {pkg.get('sound_design', '')}",
        f"\n📜 **Thriller Script (Plot Twist + Loop):**\n> {pkg.get('voiceover_script', '')}\n",
        "🎥 **6 Ultra-Detailed Film Shots (Image + Motion Prompts):**",
    ]
    for idx, sc in enumerate(pkg.get("scenes") or [], 1):
        lines.append(
            f"**━━ Shot {idx} ({sc.get('sec', '')}) ━━**\n"
            f"🖼️ **Image Prompt:**\n```text\n{sc.get('image_prompt', '')}\n```\n"
            f"🎥 **Motion Prompt:**\n```text\n{sc.get('motion_prompt', '')}\n```\n"
            f"✂️ *CapCut:* {sc.get('capcut_edit', '')}"
        )
    lines.append(f"\n📲 **Caption:** {pkg.get('caption_and_hashtags', '')}")
    return "\n".join(lines)


def main():
    now_str = datetime.now(PKT).strftime("%a %d %b %Y — %I:%M %p PKT")
    history = load_history()
    history["run_count"] = int(history.get("run_count", 0)) + 1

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

    mystery_pkg = build_mystery_package(history)
    if mystery_pkg.get("episode_title"):
        history["mystery_titles"].append(mystery_pkg["episode_title"])

    save_history(history)

    islamic_files = generate_voice_assets(
        islamic_pkg.get("voiceover_script", ""),
        "en-US-AndrewMultilingualNeural", "-4%", "-2Hz", "NOOR_e_Eman"
    )
    post_discord(format_islamic_msg(now_str, islamic_pkg), islamic_files)
    time.sleep(1.5)

    mystery_files = generate_voice_assets(
        mystery_pkg.get("voiceover_script", ""),
        "en-US-ChristopherNeural", "-4%", "-4Hz", "Midnight_Archive"
    )
    post_discord(format_mystery_msg(now_str, mystery_pkg), mystery_files)
    print("Both daily content packages + MP3/SRT assets sent successfully.")


if __name__ == "__main__":
    main()
