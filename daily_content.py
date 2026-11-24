import os
import re
import time
import requests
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


def post_discord(text):
    url = os.getenv("DISCORD_WEBHOOK", "").strip()
    if not url:
        raise RuntimeError("DISCORD_WEBHOOK secret nahi mili.")
    chunks, cur = [], ""
    for line in (text or "").split("\n"):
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


def ask_groq(prompt):
    key = os.getenv("GROQ_API_KEY", "").strip()
    client = Groq(api_key=key, timeout=60.0)
    models = [m.id for m in client.models.list().data if getattr(m, "active", True)]
    chat = [m for m in models if not any(k in m.lower() for k in NON_CHAT)]
    ranked = [m for m in PREFERRED if m in chat] + [m for m in sorted(chat) if m not in PREFERRED]
    last_err = None
    for m in ranked[:8]:
        try:
            r = client.chat.completions.create(model=m, messages=[{"role": "user", "content": prompt}])
            out = r.choices[0].message.content or ""
            return re.sub(r"<think>.*?</think>", "", out, flags=re.DOTALL | re.IGNORECASE).strip()
        except Exception as e:
            last_err = e
    raise RuntimeError(f"Groq fail: {last_err}")


def main():
    now = datetime.now(PKT)
    day_idx = now.timetuple().tm_yday
    islamic_topic = ISLAMIC_TOPICS[day_idx % len(ISLAMIC_TOPICS)]
    tech_topic = HOW_IT_WORKS_TOPICS[day_idx % len(HOW_IT_WORKS_TOPICS)]
    date_str = now.strftime("%a %d %b %Y")

    p_islamic = (
        "Create a short, heartwarming 100% ENGLISH 3D animated TikTok pack (NOT a long story—just 4 simple visual teaching clips) "
        f"on this daily Islamic good habit: {islamic_topic}.\n\n"
        f"FIXED CHARACTER (paste exact look in every image prompt): {FIXED_CHARACTER}\n"
        "Strict Rules: No depiction of Prophets/Sahaba/Angels. No music—only natural peaceful ambient sounds. "
        "Keep English simple, warm, and authentic. Do not invent fake Hadith references.\n\n"
        "Output EXACTLY:\n"
        "TITLE:\n"
        "ENGLISH VOICEOVER (40-50 words, calm warm kids narrator, 4 short sentences matching 4 clips):\n"
        "CLIP 1 IMAGE PROMPT (include fixed character + action + lighting, vertical 9:16, no text):\n"
        "CLIP 1 CAPCUT/MOTION NOTE (1 short line):\n"
        "CLIP 2 IMAGE PROMPT:\n"
        "CLIP 2 CAPCUT/MOTION NOTE:\n"
        "CLIP 3 IMAGE PROMPT:\n"
        "CLIP 3 CAPCUT/MOTION NOTE:\n"
        "CLIP 4 IMAGE PROMPT:\n"
        "CLIP 4 CAPCUT/MOTION NOTE:\n"
        "TIKTOK CAPTION & 6 HASHTAGS:"
    )
    islamic_pack = ask_groq(p_islamic)

    p_tech = (
        "Create a viral 100% ENGLISH 65-second TikTok / YouTube Shorts explainer pack (High-RPM Tier-1 US/UK style) "
        f"on: {tech_topic}.\n"
        "CRITICAL COST RULE: The creator uses ZERO expensive AI video credits. They generate ultra-clean 3D cutaway / X-ray "
        "STILL IMAGES (free tools) and animate them in CapCut using Zoom-In, Pan, and Pop transitions.\n\n"
        "Output EXACTLY:\n"
        "HOOK (first 3 seconds):\n"
        "ENGLISH VOICEOVER SCRIPT (155-175 words so final video exceeds 60 seconds for High RPM; crisp punchy sentences):\n"
        "7 SCENES — For Scene 1 to Scene 7 write:\n"
        "  SCENE k IMAGE PROMPT: ultra-detailed realistic 3D technical cutaway / cross-section illustration on dark studio background, "
        "glowing highlight on active mechanical part, studio rim lighting, vertical 9:16, no text, no watermark.\n"
        "  SCENE k CAPCUT EFFECT: (e.g., Slow Zoom In 100%->118% + subtle mechanical click SFX)\n"
        "TIKTOK CAPTION & 6 HIGH-RPM HASHTAGS:"
    )
    tech_pack = ask_groq(p_tech)

    post_discord(
        f"🕌 **DAILY PACK 1 — ISLAMIC 3D CARTOON ({date_str})**\n"
        f"Topic: **{islamic_topic}**\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━\n{islamic_pack}"
    )
    post_discord(
        f"⚙️ **DAILY PACK 2 — HOW IT WORKS 3D / HIGH-RPM ({date_str})**\n"
        f"Topic: **{tech_topic}** *(Zero Video Credits — Images + CapCut Zoom)*\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━\n{tech_pack}"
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
