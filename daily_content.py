import os
import re
import json
import time
import asyncio
import requests
import edge_tts
from datetime import datetime, timezone, timedelta
from groq import Groq

PKT = timezone(timedelta(hours=5))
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

ISLAMIC_TOPICS = [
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

HOW_IT_WORKS_TOPICS = [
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


def post_audio(filepath, caption):
    url = get_webhook()
    if not os.path.exists(filepath):
        return
    with open(filepath, "rb") as f:
        r = requests.post(
            url,
            data={"content": caption},
            files={"file": (os.path.basename(filepath), f, "audio/mpeg")},
            timeout=45,
        )
    if r.status_code not in (200, 204):
        print("Audio upload warning:", r.status_code, r.text[:200])
    time.sleep(1.0)


async def _make_mp3(text, voice, rate, filepath):
    comm = edge_tts.Communicate(text=text, voice=voice, rate=rate)
    await comm.save(filepath)


def generate_mp3(text, voice, rate, filepath):
    clean = re.sub(r"\s+", " ", (text or "").replace("*", "").replace("#", "")).strip()
    if len(clean) < 10:
        return False
    try:
        asyncio.run(_make_mp3(clean, voice, rate, filepath))
        return True
    except Exception as e:
        print("TTS error:", e)
        return False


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


def send_pack_1tap(header, data, mp3_path, mp3_label):
    post_discord(
        f"{header}\n"
        f"**Title:** {data.get('title', '')}\n"
        f"**Voiceover Script (1-Tap Copy):**\n```text\n{data.get('voiceover', '')}\n```"
    )
    scenes = data.get("scenes") or []
    for idx, sc in enumerate(scenes, 1):
        prompt_txt = (sc.get("image_prompt") or "").strip()
        motion_txt = (sc.get("capcut_note") or "").strip()
        post_discord(
            f"**Scene {idx} Image Prompt (1-Tap Copy):**\n```text\n{prompt_txt}\n```\n"
            f"🎬 *CapCut Effect:* {motion_txt}"
        )
    caption_txt = f"{data.get('caption', '')}\n{data.get('hashtags', '')}".strip()
    post_discord(f"**TikTok Caption & Hashtags (1-Tap Copy):**\n```text\n{caption_txt}\n```")
    if mp3_path and os.path.exists(mp3_path):
        post_audio(mp3_path, f"🎙️ **{mp3_label}** *(Download kar ke seedha CapCut mein lagayein)*")


def main():
    now = datetime.now(PKT)
    day_idx = now.timetuple().tm_yday
    islamic_topic = ISLAMIC_TOPICS[day_idx % len(ISLAMIC_TOPICS)]
    tech_topic = HOW_IT_WORKS_TOPICS[day_idx % len(HOW_IT_WORKS_TOPICS)]
    date_str = now.strftime("%a %d %b %Y")
    tag = now.strftime("%Y-%m-%d")

    # 1) Islamic 4-Clip Pack (100% English, Fixed Character, No Story)
    p_islamic = (
        f"Create a heartwarming 100% ENGLISH 3D animated TikTok pack (NOT a long story—just 4 simple visual teaching clips) "
        f"on this daily Islamic good habit: {islamic_topic}.\n"
        f"FIXED CHARACTER (MUST include exact visual description in EVERY scene image_prompt): {FIXED_CHARACTER}\n"
        "Strict Rules: No depiction of Prophets/Sahaba/Angels. No music—only natural ambient sounds. Do not invent fake Hadith.\n"
        "Return strict JSON with keys:\n"
        '{"title": "...", "voiceover": "45-55 words warm simple English narration, 4 clear sentences matching 4 clips, no stage directions", '
        '"scenes": [{"image_prompt": "full vertical 9:16 3D Pixar-style prompt with Little Rayyan, no text", "capcut_note": "short zoom/pan + ambient SFX"} (4 items)], '
        '"caption": "short engaging English caption", "hashtags": "6 relevant hashtags"}'
    )
    islamic_data = ask_groq_json(p_islamic)
    islamic_mp3 = f"Islamic_Rayyan_{tag}.mp3"
    ok1 = generate_mp3(islamic_data.get("voiceover", ""), "en-US-AriaNeural", "-5%", islamic_mp3)

    send_pack_1tap(
        f"🕌 **DAILY PACK 1 — ISLAMIC 3D CARTOON ({date_str})**\nTopic: **{islamic_topic}**\n━━━━━━━━━━━━━━━━━━━━━━━━",
        islamic_data,
        islamic_mp3 if ok1 else None,
        "Ready-Made English Voiceover (Islamic 3D — Little Rayyan)",
    )

    # 2) High-RPM "How It Works 3D" Pack (100% English, 65s, Zero Video Credits)
    p_tech = (
        f"Create a viral 100% ENGLISH 65-second TikTok / YouTube Shorts explainer pack (High-RPM Tier-1 US/UK style) on: {tech_topic}.\n"
        "COST RULE: Zero AI video credits—creator uses 7 ultra-clean 3D cutaway / X-ray STILL IMAGES animated with CapCut Zoom/Pan.\n"
        "Return strict JSON with keys:\n"
        '{"title": "...", "voiceover": "160-180 words crisp punchy English narration starting with a strong 3-second hook so audio exceeds 60 seconds for High RPM; pure spoken words only, no labels or brackets", '
        '"scenes": [{"image_prompt": "ultra-detailed realistic 3D technical cutaway cross-section on dark studio background, glowing active part, vertical 9:16, no text, no watermark", "capcut_note": "e.g., Slow Zoom In 100%->118% + mechanical click SFX"} (7 items)], '
        '"caption": "punchy English caption", "hashtags": "6 high-RPM hashtags"}'
    )
    tech_data = ask_groq_json(p_tech)
    tech_mp3 = f"HowItWorks_3D_{tag}.mp3"
    ok2 = generate_mp3(tech_data.get("voiceover", ""), "en-US-AndrewNeural", "+0%", tech_mp3)

    send_pack_1tap(
        f"⚙️ **DAILY PACK 2 — HOW IT WORKS 3D / HIGH-RPM ({date_str})**\nTopic: **{tech_topic}**\n━━━━━━━━━━━━━━━━━━━━━━━━",
        tech_data,
        tech_mp3 if ok2 else None,
        "Ready-Made English Voiceover (How It Works 3D — 60s+ High RPM)",
    )


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        try:
            post_discord(f"⚠️ **Daily Content Error:** `{str(e)[:1500]}`")
        except Exception:
            pass
        raise
