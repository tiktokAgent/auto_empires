import os
import re
import time
import requests
from datetime import datetime, timezone, timedelta
from groq import Groq

PKT = timezone(timedelta(hours=5))

# Apnay MT5 Demo ya Live account ke mutabiq balance aur per-trade risk set karein
ACCOUNT_BALANCE = 1000.0
RISK_USD = 20.0          # 2% risk on $1,000 (ya $10,000 demo par $75-$100 rakh sakte hain)

ASSETS = {
    "GOLD": {"name": "Gold (XAU/USD)", "symbol": "GC=F", "spot": "XAU", "contract": 100.0, "digits": 2},
    "SILVER": {"name": "Silver (XAG/USD)", "symbol": "SI=F", "spot": "XAG", "contract": 5000.0, "digits": 3},
}

NON_CHAT = ("whisper", "tts", "guard", "embed", "moderation", "speech", "audio", "transcrib", "orpheus", "playai")
PREFERRED = [
    "openai/gpt-oss-120b",
    "llama-3.3-70b-versatile",
    "meta-llama/llama-4-maverick-17b-128e-instruct",
    "qwen/qwen3-32b",
    "openai/gpt-oss-20b",
    "llama-3.1-8b-instant",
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
        r = requests.post(url, json={"content": ch}, timeout=20)
        if r.status_code not in (200, 204):
            print("Discord post warning:", r.status_code, r.text[:200])
        time.sleep(0.8)


def ask_groq(prompt):
    key = os.getenv("GROQ_API_KEY", "").strip()
    if not key:
        raise RuntimeError("GROQ_API_KEY secret nahi mili.")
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


def ask_auditor(prompt):
    key = os.getenv("GEMINI_API_KEY", "").strip()
    if key:
        try:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={key}"
            r = requests.post(url, json={"contents": [{"parts": [{"text": prompt}]}]}, timeout=45)
            if r.status_code == 200:
                parts = r.json()["candidates"][0]["content"]["parts"]
                txt = "\n".join(p.get("text", "") for p in parts if p.get("text")).strip()
                if txt:
                    return txt, "Gemini 2.5 Flash"
        except Exception as e:
            print("Gemini fallback:", e)
    return ask_groq(prompt), "Groq Strict Auditor"


def fetch_spot_price(code):
    try:
        r = requests.get(f"https://api.gold-api.com/price/{code}", timeout=10)
        if r.status_code == 200:
            p = r.json().get("price")
            if p:
                return float(p)
    except Exception:
        pass
    return None


def fetch_candles(symbol, interval, rng):
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
    for host in ("query1.finance.yahoo.com", "query2.finance.yahoo.com"):
        try:
            r = requests.get(
                f"https://{host}/v8/finance/chart/{symbol}",
                params={"interval": interval, "range": rng},
                headers=headers,
                timeout=15,
            )
            if r.status_code != 200:
                continue
            res = (r.json().get("chart", {}).get("result") or [None])[0]
            if not res:
                continue
            q = (res.get("indicators", {}).get("quote") or [{}])[0]
            candles = [
                (float(o), float(h), float(l), float(c))
                for o, h, l, c in zip(q.get("open", []), q.get("high", []), q.get("low", []), q.get("close", []))
                if None not in (o, h, l, c)
            ]
            if len(candles) >= 20:
                return candles
        except Exception:
            continue
    return None


def resample(candles, n):
    out = []
    for i in range(0, len(candles) - n + 1, n):
        ch = candles[i:i + n]
        out.append((ch[0][0], max(x[1] for x in ch), min(x[2] for x in ch), ch[-1][3]))
    return out if len(out) >= 10 else candles


def calc_ema(vals, p):
    if len(vals) < p:
        return sum(vals) / len(vals)
    k = 2.0 / (p + 1.0)
    e = sum(vals[:p]) / p
    for v in vals[p:]:
        e = v * k + e * (1.0 - k)
    return e


def calc_rsi(closes, p=14):
    if len(closes) <= p:
        return 50.0
    gains, losses = [], []
    for i in range(1, len(closes)):
        d = closes[i] - closes[i - 1]
        gains.append(max(d, 0.0))
        losses.append(max(-d, 0.0))
    ag = sum(gains[:p]) / p
    al = sum(losses[:p]) / p
    for g, l in zip(gains[p:], losses[p:]):
        ag = (ag * (p - 1) + g) / p
        al = (al * (p - 1) + l) / p
    return 100.0 if al == 0 else 100.0 - (100.0 / (1.0 + ag / al))


def calc_atr(candles, p=14):
    if len(candles) <= p:
        return sum(h - l for _, h, l, _ in candles) / len(candles)
    trs = []
    for i in range(1, len(candles)):
        _, h, l, _ = candles[i]
        pc = candles[i - 1][3]
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    atr = sum(trs[:p]) / p
    for tr in trs[p:]:
        atr = (atr * (p - 1) + tr) / p
    return atr


def summarize(candles, offset):
    sh = [(o + offset, h + offset, l + offset, c + offset) for o, h, l, c in candles]
    cl = [x[3] for x in sh]
    hi = [x[1] for x in sh]
    lo = [x[2] for x in sh]
    p = cl[-1]
    e20, e50 = calc_ema(cl, 20), calc_ema(cl, 50)
    e200 = calc_ema(cl, 200) if len(cl) >= 60 else e50
    trend = "BULLISH" if p > e20 > e50 else ("BEARISH" if p < e20 < e50 else "RANGING")
    return {
        "p": p, "e20": e20, "e50": e50, "e200": e200, "trend": trend,
        "rsi": calc_rsi(cl), "atr": calc_atr(sh),
        "sup": min(lo[-20:]), "res": max(hi[-20:]),
    }


def snapshot(key):
    info = ASSETS[key]
    c1h = fetch_candles(info["symbol"], "1h", "30d")
    if not c1h:
        return None
    c15 = fetch_candles(info["symbol"], "15m", "5d") or c1h[-60:]
    c4h = resample(c1h, 4)
    c1d = fetch_candles(info["symbol"], "1d", "6mo") or resample(c1h, 24)

    spot = fetch_spot_price(info["spot"])
    offset = (spot - c15[-1][3]) if spot else 0.0
    d = info["digits"]
    src_note = f"Synced to live Spot {spot:.{d}f}" if spot else "Futures reference (check small spread offset on MT5)"

    t1d, t4h, t1h, t15 = summarize(c1d, offset), summarize(c4h, offset), summarize(c1h, offset), summarize(c15, offset)
    return (
        f"=== {info['name']} ({src_note}) ===\n"
        f"Current Price: {t15['p']:.{d}f}\n"
        f"[DAILY] Trend: {t1d['trend']} | EMA20: {t1d['e20']:.{d}f} | RSI: {t1d['rsi']:.1f} | Sup: {t1d['sup']:.{d}f} | Res: {t1d['res']:.{d}f}\n"
        f"[4H] Trend: {t4h['trend']} | EMA20: {t4h['e20']:.{d}f} | EMA50: {t4h['e50']:.{d}f} | RSI: {t4h['rsi']:.1f} | ATR: {t4h['atr']:.{d}f} | Sup: {t4h['sup']:.{d}f} | Res: {t4h['res']:.{d}f}\n"
        f"[1H] Trend: {t1h['trend']} | EMA20: {t1h['e20']:.{d}f} | EMA50: {t1h['e50']:.{d}f} | EMA200: {t1h['e200']:.{d}f} | RSI: {t1h['rsi']:.1f} | ATR: {t1h['atr']:.{d}f}\n"
        f"[15M] Trend: {t15['trend']} | EMA20: {t15['e20']:.{d}f} | RSI: {t15['rsi']:.1f} | ATR: {t15['atr']:.{d}f}\n"
    )


def main():
    now = datetime.now(PKT)
    now_str = now.strftime("%a %d %b %Y — %I:%M %p PKT")
    rollover_warning = (
        "NOTE: It is currently near the 3:00-4:30 AM PKT daily rollover/open window where spreads widen. "
        "Recommend a LIMIT ORDER or waiting until 4:30 AM PKT before clicking market entry."
        if (now.hour == 3 or (now.hour == 4 and now.minute < 35))
        else "Normal session liquidity window."
    )

    snaps = [s for s in (snapshot("GOLD"), snapshot("SILVER")) if s]
    if not snaps:
        post_discord(f"⚠️ **Trading Alert ({now_str})**: Market feed temporarily unavailable.")
        return
    market_text = "\n".join(snaps)

    p1 = (
        "You are an institutional Gold (XAU/USD) and Silver (XAG/USD) analyst advising a trader on MT5 who DOES NOT read charts manually.\n"
        f"Current Time: {now_str}. {rollover_warning}\n"
        f"Reference Account: ${ACCOUNT_BALANCE:.0f} (Risk per trade: ${RISK_USD:.0f}, i.e., 2%).\n"
        "Strict Rules: Pick AT MOST ONE pair (Gold OR Silver, NEVER both). Minimum 1:2 Risk-to-Reward. Hold > 5 minutes.\n"
        "If Daily/4H/1H conflict or setup is choppy, output NO TRADE.\n\n"
        f"LIVE MARKET DATA:\n{market_text}\n\n"
        "Give a super clear, beginner-friendly MT5 trade card:\n"
        "ACTION: BUY / SELL / NO TRADE (WAIT)\n"
        "PAIR: GOLD or SILVER (or NONE)\n"
        "ORDER TYPE: Market Now / Limit Order / Wait till 4:30 AM PKT\n"
        "ENTRY: <exact price>\n"
        "STOP LOSS: <exact price> (SL distance in $)\n"
        "TAKE PROFIT (1:2): <exact price>\n"
        "LOT SIZE GUIDE: <exact lot for $20 risk AND for $50 risk, assuming Gold=100oz, Silver=5000oz; minimum 0.01 lot>\n"
        "WHY (2 short lines): <simple reason>\n"
        "URDU INSTRUCTION: <2-3 simple lines in Roman Urdu telling the trader exact step to do on MT5>"
    )
    stage1 = ask_groq(p1)

    p2 = (
        "You are a strict Risk Manager auditing a proposed Gold/Silver trade.\n"
        "Reject if stop-loss is too tight (<1x 15m ATR), counter-trend on 4H, or weak R:R.\n\n"
        f"LIVE DATA:\n{market_text}\n\nPROPOSAL:\n{stage1}\n\n"
        "Output ONLY:\n"
        "FINAL VERDICT: APPROVED or REJECTED (WAIT)\n"
        "CONFIDENCE: <1-10>/10\n"
        "RISK WARNING: <1 short line>\n"
        "URDU FINAL DECISION: <2 clear lines in Roman Urdu: trade lagayen ya intezar karein>"
    )
    stage2, auditor = ask_auditor(p2)

    msg = (
        f"🔔 **GOLD & SILVER AUTO ALERT — {now_str}**\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"📊 **Trade Plan (Analyst)**\n{stage1}\n\n"
        f"🛡️ **Risk Check ({auditor})**\n{stage2}\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"⚠️ *Entry se pehle ForexFactory par red USD news check karein aur hamesha Stop-Loss zaroor lagayein.*"
    )
    post_discord(msg)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        try:
            post_discord(f"⚠️ **Trading Alert Error:** `{str(e)[:1500]}`")
        except Exception:
            pass
        raise
