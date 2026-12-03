import os
import re
import json
import time
import requests
from datetime import datetime, timezone, timedelta
from groq import Groq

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


def post_discord(text):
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
        time.sleep(0.9)


def load_history():
    if os.path.exists(HISTORY_FILE):
        try:
            with open(HISTORY_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    data.setdefault("islamic_topics", [])
                    data.setdefault("mystery_titles", [])
                    return data
        except Exception:
            pass
    return {"islamic_topics": [], "mystery_titles": []}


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


def build_islamic_package(past_topics):
    avoid = ", ".join(past_topics[-25:]) if past_topics else "None yet"
    prompt = f"""
You are an elite viral short-form director for the TikTok/Reels brand 'NOOR-e-Eman'.
180-DEGREE NICHE RULE: NO cartoons, NO kids animations, NO human faces.
Create a 35-second faceless 'Cinematic Dark-Luxury Islamic Psychology & Hidden History' video package engineered for maximum 3-second retention, saves, and shares among adult global audiences (USA/UK/global).

RETENTION & VIRALITY RULES:
1. 0.0-2.0s Payoff-First Hook: Open immediately with an intense psychological pain point (e.g., 3 AM overthinking, silent heartbreak, feeling behind in life) or a mind-blowing forgotten Islamic Golden Age / Quranic truth. Never start with generic greetings.
2. Silent-Scroll Hook Text: Bold 6-8 word overlay for frame 1 so muted viewers stop instantly.
3. Seamless Loop: The final sentence must flow grammatically and emotionally straight back into sentence 1.
4. ULTRA-DETAILED IMAGE PROMPTS (45-65 words EACH): Every image_prompt MUST describe:
   - Exact foreground textures (e.g., hand-carved cedarwood, wet marble courtyard, antique brass astrolabe, gold-embossed calligraphy pages)
   - Midground & deep atmospheric background
   - Lighting (volumetric god-rays, warm flickering oil-lantern amber vs. deep emerald midnight shadows, floating golden dust motes)
   - Camera specs (shot on 35mm anamorphic lens, f/1.4 shallow depth of field, 8K ultra-photorealistic architectural photography, vertical 9:16, no humans, no faces, no text, no watermark).
5. DEDICATED MOTION PROMPTS (25-40 words EACH): Every motion_prompt MUST give smooth, distortion-free instructions for Image-to-Video AI (Google Flow / Kling / Veo / LTX) combining slow cinematic camera movement (dolly push-in, gentle crane rise, slow pan) + natural environmental physics (drifting golden dust motes, flickering lantern flame, rain ripples, shifting light beams, 24fps smooth film motion).

Avoid repeating these past topics: {avoid}

Return strict JSON:
{{
  "topic_title": "Short unique title",
  "silent_scroll_hook": "Bold on-screen text for 0-2s",
  "voiceover_script": "Full 35-second deep English narration (approx 75-85 words) engineered to loop seamlessly into sentence 1",
  "voice_settings": "Edge-TTS: en-US-AndrewMultilingualNeural | Rate: -6% | Pitch: -3Hz",
  "asmr_sfx_cues": "Exact sound effects timeline (e.g. 0s: deep sub-bass drop + rain on stone, 12s: parchment page turn...)",
  "scenes": [
    {{
      "sec": "0-7s",
      "image_prompt": "45-65 word ultra-detailed 8K photorealistic prompt, vertical 9:16, no faces, no text, no watermark",
      "motion_prompt": "25-40 word smooth camera + environmental motion prompt for AI video generator",
      "capcut_edit": "1-line CapCut transition/speed/SFX tip"
    }},
    {{"sec": "7-14s", "image_prompt": "...", "motion_prompt": "...", "capcut_edit": "..."}},
    {{"sec": "14-21s", "image_prompt": "...", "motion_prompt": "...", "capcut_edit": "..."}},
    {{"sec": "21-28s", "image_prompt": "...", "motion_prompt": "...", "capcut_edit": "..."}},
    {{"sec": "28-35s", "image_prompt": "...", "motion_prompt": "...", "capcut_edit": "..."}}
  ],
  "caption_and_hashtags": "High-engagement English caption with question CTA + 6 targeted hashtags"
}}
"""
    return ask_ai_json(prompt)


def build_mystery_package(past_titles):
    avoid = ", ".join(past_titles[-25:]) if past_titles else "None yet"
    prompt = f"""
You are a Hollywood Neo-Noir thriller showrunner creating a 45-second mini-movie for a brand-new faceless TikTok channel 'THE MIDNIGHT ARCHIVE'.
Design this so it works BOTH with Image-to-Video AI (using the motion_prompts) AND with 0-credit CapCut zoom edits.

RETENTION & VIRALITY RULES:
1. 0.0-2.5s Impossible Mystery Hook: Open directly with a chilling contradiction or mysterious physical clue (never slow buildup).
2. Silent-Scroll Hook Text: 6-9 punchy words on frame 1.
3. Escalation & Jaw-Dropping Twist (36-45s): Build tension with concrete physical clues and end with a shocking plot twist that loops directly back into sentence 1.
4. ULTRA-DETAILED IMAGE PROMPTS (45-65 words EACH): Every image_prompt MUST include:
   - Specific subject/object close-up or atmospheric noir scene (rain-slicked 1990s train platform, brass key on wet oak desk, foggy alley streetlamp, shadowy silhouette in trench coat from behind)
   - Rich surface textures (water droplets, film grain, rusted iron, glowing neon/amber reflections)
   - Moody chiaroscuro lighting, volumetric fog, anamorphic lens flare, 35mm Kodak Vision3 film still, 8K ultra-photorealistic, vertical 9:16, no text, no watermark.
5. DEDICATED MOTION PROMPTS (25-40 words EACH): Every motion_prompt MUST describe smooth camera movement (slow tense push-in, subtle handheld tracking, slow tilt) + realistic atmospheric motion (falling rain streaks, swirling mist, flickering neon/lamp light, rising steam, 24fps cinematic film motion, no distortion).

Avoid repeating these past episode titles: {avoid}

Return strict JSON:
{{
  "episode_title": "ALL CAPS THRILLER TITLE",
  "silent_scroll_hook": "Bold frame-1 text overlay",
  "voiceover_script": "Full 45-second gripping thriller narration (approx 100-115 words) ending with a twist that loops into line 1",
  "voice_settings": "Edge-TTS: en-US-ChristopherNeural or en-GB-RyanNeural | Rate: -4% | Pitch: -4Hz",
  "sound_design": "Heartbeat, rain, clock tick, cinematic boom cues",
  "scenes": [
    {{
      "sec": "0-7s",
      "image_prompt": "45-65 word ultra-detailed 35mm Hollywood neo-noir film still prompt, vertical 9:16, no text, no watermark",
      "motion_prompt": "25-40 word smooth camera + atmospheric motion prompt for AI video generator",
      "capcut_edit": "1-line CapCut zoom/SFX tip"
    }},
    {{"sec": "7-15s", "image_prompt": "...", "motion_prompt": "...", "capcut_edit": "..."}},
    {{"sec": "15-23s", "image_prompt": "...", "motion_prompt": "...", "capcut_edit": "..."}},
    {{"sec": "23-31s", "image_prompt": "...", "motion_prompt": "...", "capcut_edit": "..."}},
    {{"sec": "31-38s", "image_prompt": "...", "motion_prompt": "...", "capcut_edit": "..."}},
    {{"sec": "38-45s", "image_prompt": "...", "motion_prompt": "...", "capcut_edit": "..."}}
  ],
  "caption_and_hashtags": "Suspenseful caption with comment-bait question + 6 hashtags"
}}
"""
    return ask_ai_json(prompt)


def format_islamic_msg(now_str, pkg):
    lines = [
        f"🕌 **CHANNEL 1: NOOR-e-Eman (180° Dark-Luxury Islamic) — {now_str}**",
        f"📌 **Topic:** `{pkg.get('topic_title', '')}`",
        f"🪝 **0-2s On-Screen Hook:** `{pkg.get('silent_scroll_hook', '')}`",
        f"🎙️ **Voice:** `{pkg.get('voice_settings', '')}`",
        f"🔊 **ASMR SFX:** {pkg.get('asmr_sfx_cues', '')}",
        f"\n📜 **Voiceover Script (Seamless Loop):**\n> {pkg.get('voiceover_script', '')}\n",
        "🎨 **5 Ultra-Detailed Scenes (Image Prompt + Motion Prompt):**",
    ]
    for idx, sc in enumerate(pkg.get("scenes") or [], 1):
        lines.append(
            f"**━━ Scene {idx} ({sc.get('sec', '')}) ━━**\n"
            f"🖼️ **Image Prompt:**\n```text\n{sc.get('image_prompt', '')}\n```\n"
            f"🎥 **Motion Prompt:**\n```text\n{sc.get('motion_prompt', '')}\n```\n"
            f"✂️ *CapCut:* {sc.get('capcut_edit', '')}"
        )
    lines.append(f"\n📲 **Caption:** {pkg.get('caption_and_hashtags', '')}")
    return "\n".join(lines)


def format_mystery_msg(now_str, pkg):
    lines = [
        f"🎬 **CHANNEL 2: THE MIDNIGHT ARCHIVE (Hollywood Neo-Noir Mystery) — {now_str}**",
        f"🎞️ **Episode:** `{pkg.get('episode_title', '')}`",
        f"🪝 **0-2s On-Screen Hook:** `{pkg.get('silent_scroll_hook', '')}`",
        f"🎙️ **Voice:** `{pkg.get('voice_settings', '')}`",
        f"🔊 **Thriller SFX:** {pkg.get('sound_design', '')}",
        f"\n📜 **Thriller Script (Plot Twist + Loop):**\n> {pkg.get('voiceover_script', '')}\n",
        "🎥 **6 Ultra-Detailed Film Shots (Image Prompt + Motion Prompt):**",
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

    islamic_pkg = build_islamic_package(history["islamic_topics"])
    if islamic_pkg.get("topic_title"):
        history["islamic_topics"].append(islamic_pkg["topic_title"])

    mystery_pkg = build_mystery_package(history["mystery_titles"])
    if mystery_pkg.get("episode_title"):
        history["mystery_titles"].append(mystery_pkg["episode_title"])

    save_history(history)

    post_discord(format_islamic_msg(now_str, islamic_pkg))
    time.sleep(1.5)
    post_discord(format_mystery_msg(now_str, mystery_pkg))
    print("Both daily content packages with detailed image & motion prompts sent successfully.")


if __name__ == "__main__":
    main()
