import os
import re
import json
import math
import time
import requests
from datetime import datetime, timezone, timedelta
from groq import Groq

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

PKT = timezone(timedelta(hours=5))
HISTORY_FILE = "trade_history.json"


def env_float(name, default):
    try:
        return float(os.getenv(name) or default)
    except Exception:
        return float(default)


ACCOUNT_BALANCE = env_float("ACCOUNT_BALANCE", 1000.0)
RISK_USD = env_float("RISK_USD", 20.0)
MAX_DAILY_LOSS_R = env_float("MAX_DAILY_LOSS_R", 2.0)
TARGET_RR = env_float("TARGET_RR", 2.5)                    # 50% close @ +1R, baqi 50% runner @ +2.5R
MAX_OPEN_TRADES = int(env_float("MAX_OPEN_TRADES", 1))
NO_TRADE_COOLDOWN_H = env_float("NO_TRADE_COOLDOWN_H", 6)
KILLZONE_START = env_float("KILLZONE_START", 10.0)         # PKT (London prep)
KILLZONE_END = env_float("KILLZONE_END", 23.0)             # PKT (NY peak)

RSI_BUY = (38.0, 66.0)
RSI_SELL = (34.0, 62.0)
MAX_EMA_DIST = 1.50

ASSETS = {
    "GOLD": {"name": "Gold (XAU/USD)", "symbol": "GC=F", "spot": "XAU", "contract": 100.0, "digits": 2, "spread": 0.30},
    "SILVER": {"name": "Silver (XAG/USD)", "symbol": "SI=F", "spot": "XAG", "contract": 5000.0, "digits": 3, "spread": 0.03},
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


def fmt(v, d=2):
    try:
        return f"{float(v):.{d}f}"
    except Exception:
        return "N/A"


def safe_float(val):
    try:
        if val is None or val == "":
            return None
        return float(str(val).replace("$", "").replace(",", "").strip())
    except Exception:
        return None


def get_webhook():
    url = os.getenv("TRADING_WEBHOOK", "").strip()
    if not url:
        raise RuntimeError("TRADING_WEBHOOK secret nahi mili!")
    return url


def _post_with_retry(url, **kwargs):
    r = None
    for _ in range(4):
        r = requests.post(url, timeout=30, **kwargs)
        if r.status_code == 429:
            try:
                wait = float(r.json().get("retry_after", 2))
            except Exception:
                wait = 2.0
            time.sleep(min(wait, 10) + 0.5)
            continue
        return r
    return r


def split_text(text, limit=1850):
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


def post_discord(text, image_path=None, image_caption=""):
    url = get_webhook()
    for ch in split_text(text):
        r = _post_with_retry(url, json={"content": ch})
        if r is not None and r.status_code not in (200, 204):
            print("Discord post warning:", r.status_code, r.text[:200])
        time.sleep(0.8)

    if image_path and os.path.exists(image_path):
        with open(image_path, "rb") as fh:
            img_bytes = fh.read()
        r = _post_with_retry(
            url,
            data={"content": image_caption or "📊 **1H Setup Chart**"},
            files={"file": (os.path.basename(image_path), img_bytes, "image/png")},
        )
        if r is not None and r.status_code not in (200, 204):
            print("Chart upload warning:", r.status_code, r.text[:200])
        time.sleep(0.8)


def default_history():
    return {
        "stats": {"wins": 0, "losses": 0, "be": 0, "expired": 0, "net_r": 0.0},
        "open_trades": [],
        "closed_trades": [],
        "signal_log": [],
        "meta": {},
    }


def load_history():
    default = default_history()
    if not os.path.exists(HISTORY_FILE):
        return default
    try:
        with open(HISTORY_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and isinstance(data.get("stats"), dict):
            for k, v in default["stats"].items():
                data["stats"].setdefault(k, v)
            for k in ("open_trades", "closed_trades", "signal_log"):
                if not isinstance(data.get(k), list):
                    data[k] = []
            if not isinstance(data.get("meta"), dict):
                data["meta"] = {}
            return data
    except Exception as e:
        print("History load warning:", e)
    return default


def save_history(data):
    tmp = HISTORY_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, HISTORY_FILE)


def log_signal(history, now_str, decision, detail=""):
    history["signal_log"].append({"time": now_str, "decision": decision, "detail": str(detail)[:300]})
    history["signal_log"] = history["signal_log"][-200:]


def parse_json_obj(raw):
    raw = re.sub(r"<think>.*?</think>", "", raw or "", flags=re.DOTALL | re.IGNORECASE).strip()
    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.IGNORECASE).strip()
    start, end = raw.find("{"), raw.rfind("}")
    if start != -1 and end != -1:
        obj = json.loads(raw[start:end + 1])
        if isinstance(obj, dict):
            return obj
    raise ValueError("Valid JSON not found")


def ask_groq_json(prompt, exclude_model=None):
    key = os.getenv("GROQ_API_KEY", "").strip()
    if not key:
        raise RuntimeError("GROQ_API_KEY secret nahi mili.")
    client = Groq(api_key=key, timeout=60.0)
    models = [m.id for m in client.models.list().data if getattr(m, "active", True)]
    chat = [m for m in models if not any(k in m.lower() for k in NON_CHAT)]
    ranked = [m for m in PREFERRED if m in chat] + [m for m in sorted(chat) if m not in PREFERRED]
    if exclude_model and len(ranked) > 1:
        ranked = [m for m in ranked if m != exclude_model] + [exclude_model]
    last_err = None
    for m in ranked[:8]:
        try:
            r = client.chat.completions.create(
                model=m,
                temperature=0.2,
                messages=[
                    {"role": "system", "content": "Return ONLY valid JSON. No markdown, no extra commentary."},
                    {"role": "user", "content": prompt},
                ],
            )
            return parse_json_obj(r.choices[0].message.content or ""), m
        except Exception as e:
            last_err = e
    raise RuntimeError(f"Groq JSON fail: {last_err}")


def discover_gemini_models(key):
    preferred_order = ["gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-2.5-pro", "gemini-2.0-flash"]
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
                return ([x for x in preferred_order if x in found] + [x for x in found if x not in preferred_order])[:5]
    except Exception:
        pass
    return preferred_order


def ask_auditor_json(prompt, exclude_groq_model=None):
    key = os.getenv("GEMINI_API_KEY", "").strip()
    if key:
        sys_prompt = "Return ONLY valid JSON with no extra text.\n\n" + prompt
        for model in discover_gemini_models(key):
            try:
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
                body = {
                    "contents": [{"parts": [{"text": sys_prompt}]}],
                    "generationConfig": {"temperature": 0.2, "responseMimeType": "application/json"},
                }
                r = requests.post(url, json=body, headers={"x-goog-api-key": key}, timeout=45)
                if r.status_code == 200:
                    parts = r.json()["candidates"][0]["content"]["parts"]
                    txt = "\n".join(p.get("text", "") for p in parts if p.get("text")).strip()
                    if txt:
                        return parse_json_obj(txt), f"Gemini ({model})"
            except Exception:
                pass
    data, g_model = ask_groq_json(prompt, exclude_model=exclude_groq_model)
    return data, f"Dual-AI Auditor ({g_model})"


def fetch_usd_news(now_pkt):
    url = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
    for attempt in range(2):
        try:
            r = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
            if r.status_code != 200:
                if attempt == 0:
                    time.sleep(2)
                    continue
                return "⚠️ News feed available nahi (khud check karein).", False
            events = r.json()
            today_red, danger_titles = [], []
            danger = False
            for ev in events:
                if (ev.get("country") or "").upper() != "USD" or (ev.get("impact") or "").lower() != "high":
                    continue
                raw_date = ev.get("date")
                if not raw_date:
                    continue
                try:
                    ev_dt = datetime.fromisoformat(raw_date.replace("Z", "+00:00")).astimezone(PKT)
                except Exception:
                    continue
                title = ev.get("title", "USD News")
                diff_min = (ev_dt - now_pkt).total_seconds() / 60.0
                if ev_dt.date() == now_pkt.date():
                    today_red.append(f"• **{ev_dt.strftime('%I:%M %p PKT')}** — {title}")
                if -60 <= diff_min <= 90:
                    danger = True
                    danger_titles.append(f"{title} at {ev_dt.strftime('%I:%M %p PKT')}")
            if not today_red:
                return "✅ Aaj koi High-Impact (Red) USD news nahi hai.", False
            summary = "\n".join(today_red)
            if danger:
                summary += "\n🚨 **DANGER WINDOW:** " + ", ".join(danger_titles) + " (±90 min mein trade avoid karein!)"
            return summary, danger
        except Exception as e:
            if attempt == 1:
                return f"⚠️ News check error ({str(e)[:50]}) — khud check karein.", False
            time.sleep(2)
    return "⚠️ News check nahi ho saka.", False


def fetch_spot_price(code):
    try:
        r = requests.get(f"https://api.gold-api.com/price/{code}", timeout=10)
        if r.status_code == 200 and r.json().get("price"):
            return float(r.json()["price"])
    except Exception:
        pass
    return None


def fetch_candles_ts(symbol, interval, rng):
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
    for attempt in range(2):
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
                ts_list = res.get("timestamp") or []
                q = (res.get("indicators", {}).get("quote") or [{}])[0]
                candles = [
                    (int(t), float(o), float(h), float(l), float(c))
                    for t, o, h, l, c in zip(ts_list, q.get("open", []), q.get("high", []), q.get("low", []), q.get("close", []))
                    if None not in (t, o, h, l, c)
                ]
                candles.sort(key=lambda x: x[0])
                if len(candles) >= 20:
                    return candles
            except Exception:
                continue
        time.sleep(1.5)
    return None


def strip_ts(candles_ts):
    return [(o, h, l, c) for _, o, h, l, c in candles_ts]


def resample_ts(candles_ts, hours):
    bucket = hours * 3600
    out, cur_key, cur = [], None, None
    for ts, o, h, l, c in candles_ts:
        k = ts // bucket
        if k != cur_key:
            if cur:
                out.append(tuple(cur))
            cur_key, cur = k, [o, h, l, c]
        else:
            cur[1] = max(cur[1], h)
            cur[2] = min(cur[2], l)
            cur[3] = c
    if cur:
        out.append(tuple(cur))
    return out


def calc_ema_series(vals, p):
    if not vals:
        return []
    k = 2.0 / (p + 1.0)
    out = [vals[0]]
    for v in vals[1:]:
        out.append(v * k + out[-1] * (1.0 - k))
    return out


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
    ag, al = sum(gains[:p]) / p, sum(losses[:p]) / p
    for g, l in zip(gains[p:], losses[p:]):
        ag, al = (ag * (p - 1) + g) / p, (al * (p - 1) + l) / p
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


def summarize(candles, offset=0.0):
    sh = [(o + offset, h + offset, l + offset, c + offset) for o, h, l, c in candles]
    cl, hi, lo = [x[3] for x in sh], [x[1] for x in sh], [x[2] for x in sh]
    p = cl[-1]
    e20, e50 = calc_ema(cl, 20), calc_ema(cl, 50)
    trend = "BULLISH" if p > e20 > e50 else ("BEARISH" if p < e20 < e50 else "RANGING")
    struct = "BULLISH" if e20 > e50 else ("BEARISH" if e20 < e50 else "RANGING")
    return {
        "p": p, "e20": e20, "e50": e50, "trend": trend, "struct": struct,
        "rsi": calc_rsi(cl), "atr": calc_atr(sh),
        "sup": min(lo[-20:]), "res": max(hi[-20:]),
    }


def fetch_dxy_context():
    """US Dollar Index (DXY) inverse correlation filter for Gold & Silver."""
    c1h_ts = fetch_candles_ts("DX-Y.NYB", "1h", "15d")
    if not c1h_ts:
        return {"trend": "UNKNOWN", "rsi": 50.0, "p": 0.0, "label": "DXY feed unavailable (neutral)"}
    s = summarize(strip_ts(c1h_ts), 0.0)
    return {
        "trend": s["trend"],
        "rsi": s["rsi"],
        "p": s["p"],
        "label": f"DXY `{s['p']:.2f}` | 1H Trend: `{s['trend']}` (RSI `{s['rsi']:.1f}`)",
    }


def check_15m_rejection(c15, direction):
    """Requires 15M bullish/bearish confirmation or wick rejection before entering."""
    if len(c15) < 2:
        return True, "15M candle ok"
    po, ph, pl, pc = c15[-2]
    o, h, l, c = c15[-1]
    body = abs(c - o)
    lower_wick = min(o, c) - l
    upper_wick = h - max(o, c)

    if direction == "BUY":
        if c > o or lower_wick > body * 1.1 or c > ph:
            return True, "15M bullish bounce/rejection confirmed"
        return False, "15M abhi red/falling hai (bullish bounce candle ka intezar)"
    if direction == "SELL":
        if c < o or upper_wick > body * 1.1 or c < pl:
            return True, "15M bearish rejection confirmed"
        return False, "15M abhi green/rising hai (bearish rejection candle ka intezar)"
    return False, "No direction"


def evaluate_confluence_gate(mdata, dxy_info):
    t1d, t4h, t1h, t15 = mdata["t1d"], mdata["t4h"], mdata["t1h"], mdata["t15"]
    if mdata.get("stale"):
        return "NONE", "Market band ya data purana (stale) hai — signal nahi liya gaya."
    p = t15["p"]
    atr1h = max(t1h["atr"], 1e-6)
    dist = abs(p - t1h["e20"]) / atr1h

    if t1d["struct"] == "BULLISH" and t4h["struct"] == "BULLISH" and t1h["struct"] == "BULLISH":
        if dxy_info["trend"] == "BULLISH" and dxy_info["rsi"] > 60.0:
            return "NONE", f"DXY strong BULLISH (RSI {dxy_info['rsi']:.1f}) — Gold/Silver BUY risky hai."
        if t4h["rsi"] >= 72.0:
            return "NONE", f"4H RSI {t4h['rsi']:.1f} overbought — BUY risky hai."
        if not (RSI_BUY[0] <= t1h["rsi"] <= RSI_BUY[1] and dist <= MAX_EMA_DIST):
            return "NONE", f"Bullish structure lekin pullback zone mein nahi (RSI {t1h['rsi']:.1f}, EMA20 dist {dist:.2f}x ATR)."
        rej_ok, rej_msg = check_15m_rejection(mdata["c15"], "BUY")
        if not rej_ok:
            return "NONE", rej_msg
        return "BUY", f"A+ Confluence: 1D+4H+1H BULLISH struct, DXY {dxy_info['trend']}, RSI {t1h['rsi']:.1f}, {rej_msg}."

    if t1d["struct"] == "BEARISH" and t4h["struct"] == "BEARISH" and t1h["struct"] == "BEARISH":
        if dxy_info["trend"] == "BEARISH" and dxy_info["rsi"] < 40.0:
            return "NONE", f"DXY strong BEARISH (RSI {dxy_info['rsi']:.1f}) — Gold/Silver SELL risky hai."
        if t4h["rsi"] <= 28.0:
            return "NONE", f"4H RSI {t4h['rsi']:.1f} oversold — SELL risky hai."
        if not (RSI_SELL[0] <= t1h["rsi"] <= RSI_SELL[1] and dist <= MAX_EMA_DIST):
            return "NONE", f"Bearish structure lekin pullback zone mein nahi (RSI {t1h['rsi']:.1f}, EMA20 dist {dist:.2f}x ATR)."
        rej_ok, rej_msg = check_15m_rejection(mdata["c15"], "SELL")
        if not rej_ok:
            return "NONE", rej_msg
        return "SELL", f"A+ Confluence: 1D+4H+1H BEARISH struct, DXY {dxy_info['trend']}, RSI {t1h['rsi']:.1f}, {rej_msg}."

    return "NONE", f"Structure conflict (1D:{t1d['struct']} | 4H:{t4h['struct']} | 1H:{t1h['struct']}) — alignment nahi hai."


def load_asset_data(key, now_ts, dxy_info):
    info = ASSETS[key]
    c1h_ts = fetch_candles_ts(info["symbol"], "1h", "30d")
    if not c1h_ts:
        return None
    c15_ts = fetch_candles_ts(info["symbol"], "15m", "5d") or c1h_ts[-60:]
    c1d_ts = fetch_candles_ts(info["symbol"], "1d", "6mo")
    c1h, c15 = strip_ts(c1h_ts), strip_ts(c15_ts)
    c4h = resample_ts(c1h_ts, 4)
    c1d = strip_ts(c1d_ts) if c1d_ts else resample_ts(c1h_ts, 24)

    d = info["digits"]
    last_close = c15[-1][3]
    spot = fetch_spot_price(info["spot"])
    offset = 0.0
    if spot and abs(spot - last_close) / max(last_close, 1e-9) <= 0.02:
        offset = spot - last_close
        src_note = f"Synced to live Spot {spot:.{d}f}"
    else:
        src_note = "Futures reference"

    stale = (now_ts - c15_ts[-1][0]) > 2 * 3600

    t1d, t4h, t1h, t15 = summarize(c1d, offset), summarize(c4h, offset), summarize(c1h, offset), summarize(c15, offset)
    mdata = {
        "c1h": c1h, "c15": c15, "c15_ts": c15_ts, "offset": offset, "price": t15["p"], "stale": stale,
        "t1d": t1d, "t4h": t4h, "t1h": t1h, "t15": t15,
    }
    gate_dir, gate_reason = evaluate_confluence_gate(mdata, dxy_info)
    mdata["gate_dir"] = gate_dir
    mdata["gate_reason"] = gate_reason

    mdata["text"] = (
        f"=== {info['name']} ({src_note}) ===\n"
        f"Current Price: {t15['p']:.{d}f} | {dxy_info['label']} | HARD CONFLUENCE GATE: {gate_dir} ({gate_reason})\n"
        f"[DAILY] Struct: {t1d['struct']} | Trend: {t1d['trend']} | EMA20: {t1d['e20']:.{d}f} | RSI: {t1d['rsi']:.1f} | Sup: {t1d['sup']:.{d}f} | Res: {t1d['res']:.{d}f}\n"
        f"[4H] Struct: {t4h['struct']} | Trend: {t4h['trend']} | EMA20: {t4h['e20']:.{d}f} | EMA50: {t4h['e50']:.{d}f} | RSI: {t4h['rsi']:.1f} | ATR: {t4h['atr']:.{d}f} | Sup: {t4h['sup']:.{d}f} | Res: {t4h['res']:.{d}f}\n"
        f"[1H] Struct: {t1h['struct']} | Trend: {t1h['trend']} | EMA20: {t1h['e20']:.{d}f} | EMA50: {t1h['e50']:.{d}f} | RSI: {t1h['rsi']:.1f} | ATR: {t1h['atr']:.{d}f} | Sup: {t1h['sup']:.{d}f} | Res: {t1h['res']:.{d}f}\n"
        f"[15M] Struct: {t15['struct']} | Trend: {t15['trend']} | EMA20: {t15['e20']:.{d}f} | RSI: {t15['rsi']:.1f} | ATR: {t15['atr']:.{d}f}\n"
    )
    return mdata


def generate_chart_png(pair_key, mdata, action="NO TRADE", entry=None, sl=None, tp=None, valid_levels=False):
    try:
        info = ASSETS[pair_key]
        d = info["digits"]
        offset = mdata["offset"]
        all_c = [(o + offset, h + offset, l + offset, c + offset) for o, h, l, c in mdata["c1h"]]
        closes_all = [c[3] for c in all_c]
        ema20 = calc_ema_series(closes_all, 20)[-60:]
        ema50 = calc_ema_series(closes_all, 50)[-60:]
        candles = all_c[-60:]

        fig, ax = plt.subplots(figsize=(10, 5.2), dpi=130)
        fig.patch.set_facecolor("#131722")
        ax.set_facecolor("#131722")

        for idx, (o, h, l, c) in enumerate(candles):
            color = "#26a69a" if c >= o else "#ef5350"
            ax.plot([idx, idx], [l, h], color=color, linewidth=1.1, zorder=2)
            ax.bar(idx, max(abs(c - o), (h - l) * 0.03 + 1e-6), bottom=min(o, c), width=0.62, color=color, edgecolor=color, zorder=3)

        xs = list(range(len(candles)))
        ax.plot(xs, ema20, color="#29b6f6", linewidth=1.2, alpha=0.85, label="EMA 20")
        ax.plot(xs, ema50, color="#ffa726", linewidth=1.2, alpha=0.85, label="EMA 50")
        live_p = mdata["price"]
        ax.axhline(live_p, color="#b2b5be", linestyle=":", linewidth=1.0, alpha=0.8, label=f"Live: {live_p:.{d}f}")

        if valid_levels and action in ("BUY", "SELL") and None not in (entry, sl, tp):
            tp1 = entry + (entry - sl) if action == "BUY" else entry - (sl - entry)
            ax.axhline(entry, color="#2196f3", linestyle="-", linewidth=1.6, label=f"ENTRY: {entry:.{d}f}")
            ax.axhline(sl, color="#ff5252", linestyle="--", linewidth=1.6, label=f"SL: {sl:.{d}f}")
            ax.axhline(tp1, color="#ffd54f", linestyle=":", linewidth=1.4, label=f"TP1 (50% @ +1R): {tp1:.{d}f}")
            ax.axhline(tp, color="#00e676", linestyle="--", linewidth=1.6, label=f"TP2 (Runner): {tp:.{d}f}")
            title_txt = f"{info['name']} — 1H Chart | {action} A+ SETUP"
        else:
            sup, res = mdata["t1h"]["sup"], mdata["t1h"]["res"]
            ax.axhline(res, color="#ff5252", linestyle="--", linewidth=1.2, alpha=0.8, label=f"1H Res: {res:.{d}f}")
            ax.axhline(sup, color="#00e676", linestyle="--", linewidth=1.2, alpha=0.8, label=f"1H Sup: {sup:.{d}f}")
            title_txt = f"{info['name']} — 1H Chart | Key Support & Resistance"

        ax.set_title(title_txt, color="#ffffff", fontsize=12, fontweight="bold", pad=10)
        ax.tick_params(colors="#b2b5be", labelsize=9)
        ax.grid(True, color="#2a2e39", linestyle="-", linewidth=0.5, alpha=0.7)
        for spine in ax.spines.values():
            spine.set_color("#2a2e39")

        leg = ax.legend(loc="upper left", frameon=True, facecolor="#1e222d", edgecolor="#2a2e39", fontsize=8.5)
        for txt in leg.get_texts():
            txt.set_color("#e0e3eb")

        out_path = f"chart_{pair_key}.png"
        plt.tight_layout()
        plt.savefig(out_path, facecolor=fig.get_facecolor())
        plt.close(fig)
        return out_path
    except Exception as e:
        plt.close("all")
        print("Chart gen warning:", e)
        return None


def evaluate_open_trades(history, market_map, now_ts, today_pkt):
    still_open, updates = [], []
    for tr in history.get("open_trades", []):
        pair = tr.get("pair", "").upper()
        mdata = market_map.get(pair)
        if not mdata:
            still_open.append(tr)
            continue

        offset = mdata["offset"]
        entry, sl, tp = float(tr["entry"]), float(tr["sl"]), float(tr["tp"])
        action = tr["action"].upper()
        rr = float(tr.get("rr") or TARGET_RR)
        d = ASSETS[pair]["digits"]
        risk_dist = abs(entry - sl)
        be_protected = bool(tr.get("be_alerted"))

        outcome = None
        for ts, _, h, l, _ in mdata["c15_ts"]:
            if ts <= tr.get("ts", 0):
                continue
            hi, lo = h + offset, l + offset
            sl_now = entry if be_protected else sl
            if action == "BUY":
                if lo <= sl_now:
                    outcome = "PARTIAL_BE" if be_protected else "LOSS"
                    break
                if hi >= tp:
                    outcome = "WIN"
                    break
                if risk_dist > 1e-9 and (hi - entry) / risk_dist >= 1.0:
                    be_protected = True
            elif action == "SELL":
                if hi >= sl_now:
                    outcome = "PARTIAL_BE" if be_protected else "LOSS"
                    break
                if lo <= tp:
                    outcome = "WIN"
                    break
                if risk_dist > 1e-9 and (entry - lo) / risk_dist >= 1.0:
                    be_protected = True

        if outcome == "WIN":
            total_r = round(0.5 * 1.0 + 0.5 * rr, 2) if (be_protected or tr.get("be_alerted")) else round(rr, 2)
            history["stats"]["wins"] += 1
            history["stats"]["net_r"] = round(history["stats"]["net_r"] + total_r, 2)
            tr["result"], tr["r_result"], tr["closed_ts"], tr["closed_date_pkt"] = f"WIN (+{total_r:.2f}R)", total_r, now_ts, today_pkt
            tr["session"] = "London" if "12:" in tr.get("time_pkt", "") or "01:" in tr.get("time_pkt", "") or "02:" in tr.get("time_pkt", "") or "03:" in tr.get("time_pkt", "") or "04:" in tr.get("time_pkt", "") else "NY"
            history["closed_trades"].append(tr)
            updates.append(f"✅ **TP2 HIT (FULL WIN +{total_r:.2f}R):** {pair} {action} @ `{entry:.{d}f}` → TP `{tp:.{d}f}`")
        elif outcome == "PARTIAL_BE":
            history["stats"]["wins"] += 1
            history["stats"]["be"] = history["stats"].get("be", 0) + 1
            history["stats"]["net_r"] = round(history["stats"]["net_r"] + 0.5, 2)
            tr["result"], tr["r_result"], tr["closed_ts"], tr["closed_date_pkt"] = "PARTIAL WIN (+0.5R)", 0.5, now_ts, today_pkt
            history["closed_trades"].append(tr)
            updates.append(f"💰 **50% PARTIAL PROFIT LOCKED (+0.5R Net):** {pair} {action} @ `{entry:.{d}f}` (50% @ +1R booked, baqi entry par safe close)")
        elif outcome == "LOSS":
            history["stats"]["losses"] += 1
            history["stats"]["net_r"] = round(history["stats"]["net_r"] - 1.0, 2)
            tr["result"], tr["r_result"], tr["closed_ts"], tr["closed_date_pkt"] = "LOSS (-1.0R)", -1.0, now_ts, today_pkt
            history["closed_trades"].append(tr)
            updates.append(f"❌ **SL HIT (LOSS -1.0R):** {pair} {action} @ `{entry:.{d}f}` → SL `{sl:.{d}f}`")
        elif now_ts - tr.get("ts", now_ts) > 48 * 3600:
            history["stats"]["expired"] += 1
            tr["result"], tr["r_result"], tr["closed_ts"], tr["closed_date_pkt"] = "EXPIRED (48h)", 0.0, now_ts, today_pkt
            history["closed_trades"].append(tr)
            updates.append(f"⏱️ **EXPIRED (48h):** {pair} {action} @ `{entry:.{d}f}`")
        else:
            live_p = mdata["price"]
            fl_r = ((live_p - entry) if action == "BUY" else (entry - live_p)) / risk_dist if risk_dist > 1e-9 else 0.0
            if be_protected and not tr.get("be_alerted"):
                tr["be_alerted"] = True
                updates.append(
                    f"💰 **+1.0R PARTIAL PROFIT & BREAK-EVEN ALERT:** {pair} {action} @ `{entry:.{d}f}` — "
                    f"**MT5 par 50% lot close kar ke profit book karein aur baqi 50% ka SL Entry (`{entry:.{d}f}`) par shift kar dein!**"
                )
            else:
                be_tag = " *(50% Booked + Runner Risk-Free)*" if be_protected else ""
                updates.append(f"🟡 **ACTIVE{be_tag}:** {pair} {action} @ `{entry:.{d}f}` | Live: `{live_p:.{d}f}` ({fl_r:+.2f}R) | SL `{sl:.{d}f}` | TP `{tp:.{d}f}`")
            still_open.append(tr)

    history["open_trades"] = still_open
    history["closed_trades"] = history["closed_trades"][-300:]
    return updates


def check_daily_loss_lock(history, today_pkt):
    daily_r, daily_losses = 0.0, 0
    for tr in history.get("closed_trades", []):
        if tr.get("closed_date_pkt") == today_pkt:
            r_val = float(tr.get("r_result") or 0.0)
            daily_r += r_val
            if r_val < 0:
                daily_losses += 1
    return (daily_r <= -MAX_DAILY_LOSS_R) or (daily_losses >= 2), round(daily_r, 2), daily_losses


def perf_summary(history):
    rows = []
    for t in history.get("closed_trades", []):
        res = str(t.get("result", ""))
        if res.startswith(("WIN", "LOSS", "BREAK-EVEN", "PARTIAL")):
            rows.append((t.get("pair", "?"), float(t.get("r_result") or 0.0)))
    if not rows:
        return ""
    n = len(rows)
    rs = [r for _, r in rows]
    gross_win = sum(r for r in rs if r > 0)
    gross_loss = abs(sum(r for r in rs if r < 0))
    pf = f"{gross_win / gross_loss:.2f}" if gross_loss > 0 else "∞"
    avg_r = sum(rs) / n
    peak, run, max_dd = 0.0, 0.0, 0.0
    for r in rs:
        run += r
        peak = max(peak, run)
        max_dd = max(max_dd, peak - run)
    pair_txt = []
    for p in ("GOLD", "SILVER"):
        w = sum(1 for pp, r in rows if pp == p and r > 0)
        l = sum(1 for pp, r in rows if pp == p and r < 0)
        if w or l:
            pair_txt.append(f"{p} {w}W/{l}L")
    return f"📉 **Last {n} trades:** Avg `{avg_r:+.2f}R` | Profit Factor `{pf}` | Max Drawdown `{max_dd:.1f}R`" + (" | " + " , ".join(pair_txt) if pair_txt else "")


def format_scorecard(history, updates):
    st = history["stats"]
    w, l, be = st["wins"], st["losses"], st.get("be", 0)
    decided = w + l
    wr = (w / decided * 100.0) if decided > 0 else 0.0
    header = f"🏆 **Wins:** {w} | 💰 **Partial/BE:** {be} | ❌ **Losses:** {l} | 🎯 **Win Rate:** {wr:.1f}% | 📈 **Net:** {st['net_r']:+.1f}R"
    perf = perf_summary(history)
    if perf:
        header += "\n" + perf
    if updates:
        return header + "\n" + "\n".join(updates)
    return header + "\n• *Abhi koi pichli active trade tracked nahi hai (agla A+ APPROVED signal khud track hoga).*"


def maybe_post_weekly_equity(history, now):
    """Every Sunday PKT, posts a visual Equity Curve chart and session analytics."""
    if now.weekday() != 6:
        return
    week_key = now.strftime("%Y-W%W")
    if history["meta"].get("last_weekly_report") == week_key:
        return
    closed = [t for t in history.get("closed_trades", []) if str(t.get("result", "")).startswith(("WIN", "LOSS", "BREAK-EVEN", "PARTIAL"))]
    if len(closed) < 3:
        return

    history["meta"]["last_weekly_report"] = week_key
    save_history(history)

    cum = [0.0]
    for t in closed:
        cum.append(round(cum[-1] + float(t.get("r_result") or 0.0), 2))

    eq_path = "weekly_equity.png"
    try:
        fig, ax = plt.subplots(figsize=(9, 4.2), dpi=130)
        fig.patch.set_facecolor("#131722")
        ax.set_facecolor("#131722")
        ax.plot(range(len(cum)), cum, color="#00e676", linewidth=2.4, marker="o", markersize=4)
        ax.axhline(0, color="#64748b", linestyle="--", linewidth=1)
        ax.set_title("Weekly Cumulative Performance (Net R)", color="#ffffff", fontsize=12, fontweight="bold")
        ax.tick_params(colors="#b2b5be")
        ax.grid(True, color="#2a2e39", linewidth=0.5)
        for sp in ax.spines.values():
            sp.set_color("#2a2e39")
        plt.tight_layout()
        plt.savefig(eq_path, facecolor=fig.get_facecolor())
        plt.close(fig)
    except Exception:
        plt.close("all")
        eq_path = None

    post_discord(
        f"📅 **SUNDAY WEEKLY PERFORMANCE REPORT ({now.strftime('%d %b %Y')})**\n"
        f"{perf_summary(history)}\n"
        f"• Total Closed Trades: `{len(closed)}` | Net Growth: `{cum[-1]:+.2f}R` (~`${cum[-1] * RISK_USD:+.0f}`)",
        eq_path,
        "📈 **Weekly Equity Curve (R-Multiple)**",
    )


def build_validated_plan(s1, pair, action, md):
    info = ASSETS[pair]
    live = md["price"]
    atr = max(md["t1h"]["atr"], 1e-6)
    sl = safe_float(s1.get("sl"))
    if sl is None:
        return None, "AI ne SL nahi diya"
    entry = round(live, info["digits"])
    if action == "BUY" and not sl < entry:
        return None, "BUY ke liye SL entry se neeche hona chahiye"
    if action == "SELL" and not sl > entry:
        return None, "SELL ke liye SL entry se upar hona chahiye"
    sl_dist = abs(entry - sl)
    if sl_dist < 1.1 * atr:
        return None, "SL bohat tight hai (1.1x 1H ATR se kam)"
    if sl_dist > 3.0 * atr:
        return None, "SL bohat door hai (3x 1H ATR se zyada)"
    tp1 = entry + 1.0 * sl_dist if action == "BUY" else entry - 1.0 * sl_dist
    tp = entry + TARGET_RR * sl_dist if action == "BUY" else entry - TARGET_RR * sl_dist
    eff_dist = sl_dist + info["spread"]
    lot = math.floor(RISK_USD / (eff_dist * info["contract"]) * 100.0) / 100.0
    if lot < 0.02:
        lot = 0.02  # Minimum 0.02 lot taake +1R par 50% (0.01) partial close ho sake
    actual_risk = lot * eff_dist * info["contract"]
    if actual_risk > RISK_USD * 1.8:
        lot = 0.01
        actual_risk = lot * eff_dist * info["contract"]
    if actual_risk > RISK_USD * 1.8:
        return None, f"Minimum lot bhi risk limit se zyada hai (~${actual_risk:.1f})"
    return {
        "entry": entry, "sl": round(sl, info["digits"]),
        "tp1": round(tp1, info["digits"]), "tp": round(tp, info["digits"]),
        "rr": TARGET_RR, "lot": lot, "risk": actual_risk,
    }, ""


def main():
    now = datetime.now(PKT)
    now_ts = int(time.time())
    today_pkt = now.strftime("%Y-%m-%d")
    now_str = now.strftime("%a %d %b %Y — %I:%M %p PKT")
    news_text, news_danger = fetch_usd_news(now)
    dxy_info = fetch_dxy_context()

    market_map = {}
    for k in ("GOLD", "SILVER"):
        res = load_asset_data(k, now_ts, dxy_info)
        if res:
            market_map[k] = res

    if not market_map:
        post_discord(f"⚠️ **Trading Alert ({now_str})**: Market feed temporarily unavailable.")
        return

    history = load_history()
    trade_updates = evaluate_open_trades(history, market_map, now_ts, today_pkt)
    scorecard_text = format_scorecard(history, trade_updates)
    has_events = any(k in u for u in trade_updates for k in ("TP2 HIT", "SL HIT", "PARTIAL", "BREAK-EVEN", "EXPIRED"))

    maybe_post_weekly_equity(history, now)

    daily_locked, daily_r, _daily_losses = check_daily_loss_lock(history, today_pkt)
    open_limit = len(history["open_trades"]) >= MAX_OPEN_TRADES

    hour_dec = now.hour + now.minute / 60.0
    is_weekend = now.weekday() >= 5
    in_killzone = (KILLZONE_START <= hour_dec <= KILLZONE_END) and not is_weekend
    qualified_pairs = {k: v for k, v in market_map.items() if v["gate_dir"] in ("BUY", "SELL")}

    if not in_killzone or news_danger or daily_locked or open_limit or not qualified_pairs:
        reasons = []
        if is_weekend:
            reasons.append("Weekend — market band hai")
        if news_danger:
            reasons.append("High-Impact USD News window active (±90 min)")
        if daily_locked:
            reasons.append(f"Daily Loss Lock active ({daily_r:+.1f}R)")
        if open_limit:
            reasons.append(f"Pehle se {len(history['open_trades'])} trade open hai (limit {MAX_OPEN_TRADES})")
        if not in_killzone and not is_weekend:
            reasons.append(f"Off-Killzone hour ({now.strftime('%I:%M %p PKT')}) — sirf London/NY sessions mein A+ entries li jati hain")
        if not qualified_pairs:
            reasons.append(" | ".join(f"{k}: {v['gate_reason']}" for k, v in market_map.items()))

        log_signal(history, now_str, "NO TRADE", " ; ".join(reasons))
        meta = history["meta"]
        quiet = (
            NO_TRADE_COOLDOWN_H > 0 and not has_events
            and (now_ts - int(meta.get("last_no_trade_ts", 0))) < NO_TRADE_COOLDOWN_H * 3600
        )
        if quiet:
            save_history(history)
            return
        meta["last_no_trade_ts"] = now_ts
        save_history(history)

        diag_lines = []
        for k, v in market_map.items():
            dk = ASSETS[k]["digits"]
            dist_k = abs(v["t15"]["p"] - v["t1h"]["e20"]) / max(v["t1h"]["atr"], 1e-6)
            diag_lines.append(
                f"• `{k}`: Price `{v['price']:.{dk}f}` | 1D:`{v['t1d']['struct']}` 4H:`{v['t4h']['struct']}` 1H:`{v['t1h']['struct']}` | 1H RSI:`{v['t1h']['rsi']:.1f}` | Dist:`{dist_k:.2f}x ATR`"
            )
        diag_txt = "\n".join(diag_lines)

        chart_pair = "GOLD" if "GOLD" in market_map else next(iter(market_map))
        chart_path = generate_chart_png(chart_pair, market_map[chart_pair])
        msg = (
            f"🔔 **GOLD & SILVER A+ AUTO ALERT — {now_str}**\n"
            f"💼 Account: **${ACCOUNT_BALANCE:,.0f}** | Target Risk: **${RISK_USD:,.0f}** | 💵 {dxy_info['label']}\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"📊 **AUTO WIN/LOSS SCORECARD**\n{scorecard_text}\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"📰 **Today's High-Impact USD News**\n{news_text}\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"🛡️ **A+ Filter: `NO TRADE` (Capital Protected)**\n"
            f"• **REASON:** {' ; '.join(reasons)}\n"
            f"• **URDU DECISION:** Abhi A+ setup mukammal nahi hai. MT5 par koi nayi trade na kholain.\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"🔎 **LIVE DIAGNOSTIC**\n{diag_txt}"
        )
        post_discord(msg, chart_path, f"📊 **{ASSETS[chart_pair]['name']} — 1H Market Structure**")
        return

    market_text = "\n".join(v["text"] for v in qualified_pairs.values())
    p1 = (
        "You are an institutional Gold & Silver analyst. The Python Confluence Gate (1D+4H+1H EMA Structure + DXY + 15M Rejection) has verified an A+ setup.\n"
        f"Current Time: {now_str}. Account Balance: ${ACCOUNT_BALANCE:.2f} | Target Risk: ${RISK_USD:.2f}.\n"
        "Pick AT MOST ONE pair from the qualified pairs below and match its HARD CONFLUENCE GATE direction.\n"
        "Execution is MARKET NOW at current price. Place SL beyond 1H swing structure (1.2x to 2.5x 1H ATR).\n\n"
        f"QUALIFIED MARKET DATA:\n{market_text}\n\n"
        "Return strict JSON:\n"
        '{"action": "BUY or SELL", "pair": "GOLD or SILVER", "order_type": "Market Now", '
        '"entry": 0.0, "sl": 0.0, "tp": 0.0, "why": "2 crisp lines", "urdu_instruction": "2-3 simple MT5 steps in Roman Urdu"}'
    )
    try:
        s1, s1_model = ask_groq_json(p1)
    except Exception as e:
        log_signal(history, now_str, "AI ERROR", str(e)[:200])
        save_history(history)
        post_discord(f"⚠️ **Trading Alert ({now_str})**: AI service error `{str(e)[:150]}`.")
        return

    action = str(s1.get("action", "NO TRADE")).upper().strip()
    pair_raw = str(s1.get("pair", "")).upper()
    pair = "GOLD" if "GOLD" in pair_raw else ("SILVER" if "SILVER" in pair_raw else "NONE")

    plan, reject_reason = None, ""
    if pair in qualified_pairs and action == qualified_pairs[pair]["gate_dir"]:
        plan, reject_reason = build_validated_plan(s1, pair, action, qualified_pairs[pair])
    else:
        reject_reason = "AI ka pair/direction Confluence Gate se match nahi karta"

    entry = sl = tp1 = tp = None
    lot_str, verdict, s2, auditor = "N/A", "REJECTED", {}, "N/A"
    valid_levels = plan is not None

    if valid_levels:
        entry, sl, tp1, tp = plan["entry"], plan["sl"], plan["tp1"], plan["tp"]
        half_lot = round(plan["lot"] / 2.0, 2)
        lot_str = f"`{plan['lot']:.2f}` lot *(50% `{half_lot:.2f}` @ TP1 +1R, baqi `{half_lot:.2f}` @ TP2 | Risk ~${plan['risk']:.1f})*"
        trade_for_audit = dict(s1)
        trade_for_audit.update({"entry": entry, "sl": sl, "tp": tp, "action": action, "pair": pair})
        p2 = (
            "You are a strict Prop-Firm Risk Manager auditing an A+ Gold/Silver setup. "
            f"Reject if SL < 1.1x 1H ATR or if trade fights DXY/higher-timeframe trend.\n"
            f"DATA:\n{market_text}\nPROPOSAL:\n{json.dumps(trade_for_audit)}\n"
            'Return strict JSON: {"verdict": "APPROVED or REJECTED", "confidence": "1-10", "risk_warning": "1 short line", "urdu_decision": "2 lines in Roman Urdu"}'
        )
        try:
            s2, auditor = ask_auditor_json(p2, exclude_groq_model=s1_model)
            verdict = str(s2.get("verdict", "REJECTED")).upper().strip()
        except Exception:
            s2, auditor, verdict = {}, "Auditor unavailable", "REJECTED (Auditor unavailable)"
    else:
        action = "NO TRADE"
        verdict = f"REJECTED ({reject_reason})"

    approved = valid_levels and verdict.startswith("APPROVED")
    tracked_note = ""
    if approved:
        already = any(t.get("pair") == pair for t in history["open_trades"])
        if not already and len(history["open_trades"]) < MAX_OPEN_TRADES:
            history["open_trades"].append({
                "id": now.strftime("%Y-%m-%d_%H%M"), "time_pkt": now_str, "ts": now_ts,
                "pair": pair, "action": action, "entry": entry, "sl": sl, "tp": tp, "rr": plan["rr"], "be_alerted": False,
            })
            tracked_note = "\n📌 *Signal Auto-Tracker mein save ho gaya — +1R par 50% Partial Profit & Break-Even alert khud aayega.*"
    elif valid_levels:
        tracked_note = "\n⛔ *Auditor ne approve nahi kiya — trade na kholain.*"

    log_signal(history, now_str, "APPROVED" if approved else "REJECTED", f"{pair} {action} | {verdict}")
    save_history(history)
    chart_pair = pair if pair in market_map else next(iter(market_map))
    chart_path = generate_chart_png(chart_pair, market_map[chart_pair], action, entry, sl, tp, valid_levels)

    d = ASSETS[pair]["digits"] if pair in ASSETS else 2
    if valid_levels:
        plan_block = (
            f"📈 **A+ Trade Plan (Confluence + DXY + 15M Verified)**\n"
            f"• **ACTION:** `{action}` | **PAIR:** `{pair}` | **ORDER:** Market Now\n"
            f"• **ENTRY:** `{fmt(entry, d)}` | **SL:** `{fmt(sl, d)}` | **TP1 (50% @ +1R):** `{fmt(tp1, d)}` | **TP2 (Runner):** `{fmt(tp, d)}`\n"
            f"• **VERIFIED LOT SIZE:** {lot_str}\n"
            f"• **WHY:** {s1.get('why', '')}\n"
            f"• **URDU STEPS:** {s1.get('urdu_instruction', '')}\n\n"
            f"🛡️ **Risk Check ({auditor})**\n"
            f"• **FINAL VERDICT:** `{verdict}` | **CONFIDENCE:** `{s2.get('confidence', 'N/A')}/10`\n"
            f"• **WARNING:** {s2.get('risk_warning', '')}\n"
            f"• **URDU DECISION:** {s2.get('urdu_decision', '')}{tracked_note}\n"
        )
    else:
        plan_block = (
            f"🛡️ **A+ Filter: `NO TRADE` (Capital Protected)**\n"
            f"• **REASON:** {reject_reason}\n"
            f"• **URDU DECISION:** AI ka plan risk rules par poora nahi utra. MT5 par koi trade na kholain.\n"
        )

    msg = (
        f"🔔 **GOLD & SILVER A+ AUTO ALERT — {now_str}**\n"
        f"💼 Account: **${ACCOUNT_BALANCE:,.0f}** | Target Risk: **${RISK_USD:,.0f}** | 💵 {dxy_info['label']}\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"📊 **AUTO WIN/LOSS SCORECARD**\n{scorecard_text}\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"📰 **Today's High-Impact USD News**\n{news_text}\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"{plan_block}"
        f"━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"⚠️ *TP1 (+1R) par 50% lot close karein aur baqi ka SL Entry par rakh dein.*"
    )
    post_discord(msg, chart_path, f"📊 **{ASSETS[chart_pair]['name']} — 1H A+ Setup Chart**")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        try:
            post_discord(f"⚠️ **Trading Alert Error:** `{str(e)[:1500]}`")
        except Exception:
            pass
        raise
