import os
import re
import json
import time
import requests
from datetime import datetime, timezone, timedelta
from groq import Groq

PKT = timezone(timedelta(hours=5))
HISTORY_FILE = "trade_history.json"

ACCOUNT_BALANCE = float(os.getenv("ACCOUNT_BALANCE") or 1000.0)
RISK_USD = float(os.getenv("RISK_USD") or 20.0)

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


def get_webhook():
    url = (os.getenv("TRADING_WEBHOOK") or os.getenv("DISCORD_WEBHOOK") or "").strip()
    if not url:
        raise RuntimeError("TRADING_WEBHOOK ya DISCORD_WEBHOOK secret nahi mili.")
    return url


def post_discord(text):
    url = get_webhook()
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


def load_history():
    default = {"stats": {"wins": 0, "losses": 0, "expired": 0, "net_r": 0.0}, "open_trades": [], "closed_trades": []}
    if not os.path.exists(HISTORY_FILE):
        return default
    try:
        with open(HISTORY_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            if isinstance(data, dict) and "stats" in data:
                return data
    except Exception:
        pass
    return default


def save_history(data):
    with open(HISTORY_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)


def parse_json_obj(raw):
    raw = re.sub(r"<think>.*?</think>", "", raw or "", flags=re.DOTALL | re.IGNORECASE).strip()
    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.IGNORECASE).strip()
    start, end = raw.find("{"), raw.rfind("}")
    if start != -1 and end != -1:
        return json.loads(raw[start:end + 1])
    raise ValueError("Valid JSON not found")


def ask_groq_json(prompt):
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
            r = client.chat.completions.create(
                model=m,
                messages=[
                    {"role": "system", "content": "Return ONLY valid JSON. No markdown, no extra commentary."},
                    {"role": "user", "content": prompt},
                ],
            )
            return parse_json_obj(r.choices[0].message.content or "")
        except Exception as e:
            last_err = e
    raise RuntimeError(f"Groq JSON fail: {last_err}")


def ask_auditor_json(prompt):
    key = os.getenv("GEMINI_API_KEY", "").strip()
    if not key:
        return ask_groq_json(prompt), "Groq Strict Auditor (GEMINI_API_KEY not set)"

    last_err = "unknown"
    sys_prompt = "Return ONLY valid JSON with no extra text.\n\n" + prompt
    for model in ("gemini-2.5-flash", "gemini-2.0-flash", "gemini-2.5-flash-lite", "gemini-1.5-flash"):
        try:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}"
            r = requests.post(url, json={"contents": [{"parts": [{"text": sys_prompt}]}]}, timeout=45)
            if r.status_code == 200:
                parts = r.json()["candidates"][0]["content"]["parts"]
                txt = "\n".join(p.get("text", "") for p in parts if p.get("text")).strip()
                if txt:
                    return parse_json_obj(txt), f"Gemini ({model})"
            else:
                err_msg = ""
                try:
                    err_msg = r.json().get("error", {}).get("message", "")[:90]
                except Exception:
                    pass
                last_err = f"{model} HTTP {r.status_code} {err_msg}".strip()
        except Exception as e:
            last_err = str(e)[:90]

    print("Gemini fallback reason:", last_err)
    return ask_groq_json(prompt), f"Groq Fallback ({last_err})"


def fetch_usd_news(now_pkt):
    url = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
    headers = {"User-Agent": "Mozilla/5.0"}
    try:
        r = requests.get(url, headers=headers, timeout=15)
        if r.status_code != 200:
            return "News feed temporarily unavailable (manual check recommended).", False
        events = r.json()
        today_red, danger_titles = [], []
        danger = False
        for ev in events:
            if (ev.get("country") or "").upper() != "USD":
                continue
            if (ev.get("impact") or "").lower() != "high":
                continue
            raw_date = ev.get("date")
            if not raw_date:
                continue
            try:
                ev_dt = datetime.fromisoformat(raw_date.replace("Z", "+00:00")).astimezone(PKT)
            except Exception:
                continue
            diff_min = (ev_dt - now_pkt).total_seconds() / 60.0
            if ev_dt.date() == now_pkt.date():
                today_red.append(f"• **{ev_dt.strftime('%I:%M %p PKT')}** — {ev.get('title', 'USD News')}")
            if -60 <= diff_min <= 90:
                danger = True
                danger_titles.append(f"{ev.get('title')} at {ev_dt.strftime('%I:%M %p PKT')}")
        if not today_red:
            return "✅ Aaj koi High-Impact (Red) USD news nahi hai.", False
        summary = "\n".join(today_red)
        if danger:
            summary += "\n🚨 **DANGER WINDOW:** " + ", ".join(danger_titles) + " (±90 min mein trade avoid karein!)"
        return summary, danger
    except Exception as e:
        return f"News feed check error ({str(e)[:60]}) — manual ForexFactory check karein.", False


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


def fetch_candles_ts(symbol, interval, rng):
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
            ts_list = res.get("timestamp") or []
            q = (res.get("indicators", {}).get("quote") or [{}])[0]
            candles = [
                (int(t), float(o), float(h), float(l), float(c))
                for t, o, h, l, c in zip(
                    ts_list, q.get("open", []), q.get("high", []), q.get("low", []), q.get("close", [])
                )
                if None not in (t, o, h, l, c)
            ]
            if len(candles) >= 20:
                return candles
        except Exception:
            continue
    return None


def strip_ts(candles_ts):
    return [(o, h, l, c) for _, o, h, l, c in candles_ts]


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
    cl, hi, lo = [x[3] for x in sh], [x[1] for x in sh], [x[2] for x in sh]
    p = cl[-1]
    e20, e50 = calc_ema(cl, 20), calc_ema(cl, 50)
    e200 = calc_ema(cl, 200) if len(cl) >= 60 else e50
    trend = "BULLISH" if p > e20 > e50 else ("BEARISH" if p < e20 < e50 else "RANGING")
    return {
        "p": p, "e20": e20, "e50": e50, "e200": e200, "trend": trend,
        "rsi": calc_rsi(cl), "atr": calc_atr(sh),
        "sup": min(lo[-20:]), "res": max(hi[-20:]),
    }


def load_asset_data(key):
    info = ASSETS[key]
    c1h_ts = fetch_candles_ts(info["symbol"], "1h", "30d")
    if not c1h_ts:
        return None
    c15_ts = fetch_candles_ts(info["symbol"], "15m", "5d") or c1h_ts[-60:]
    c1d_ts = fetch_candles_ts(info["symbol"], "1d", "6mo")
    c1h = strip_ts(c1h_ts)
    c15 = strip_ts(c15_ts)
    c4h = resample(c1h, 4)
    c1d = strip_ts(c1d_ts) if c1d_ts else resample(c1h, 24)

    spot = fetch_spot_price(info["spot"])
    offset = (spot - c15[-1][3]) if spot else 0.0
    d = info["digits"]
    src_note = f"Synced to live Spot {spot:.{d}f}" if spot else "Futures reference (check small spread offset on MT5)"

    t1d, t4h, t1h, t15 = summarize(c1d, offset), summarize(c4h, offset), summarize(c1h, offset), summarize(c15, offset)
    text = (
        f"=== {info['name']} ({src_note}) ===\n"
        f"Current Price: {t15['p']:.{d}f}\n"
        f"[DAILY] Trend: {t1d['trend']} | EMA20: {t1d['e20']:.{d}f} | RSI: {t1d['rsi']:.1f} | Sup: {t1d['sup']:.{d}f} | Res: {t1d['res']:.{d}f}\n"
        f"[4H] Trend: {t4h['trend']} | EMA20: {t4h['e20']:.{d}f} | EMA50: {t4h['e50']:.{d}f} | RSI: {t4h['rsi']:.1f} | ATR: {t4h['atr']:.{d}f} | Sup: {t4h['sup']:.{d}f} | Res: {t4h['res']:.{d}f}\n"
        f"[1H] Trend: {t1h['trend']} | EMA20: {t1h['e20']:.{d}f} | EMA50: {t1h['e50']:.{d}f} | EMA200: {t1h['e200']:.{d}f} | RSI: {t1h['rsi']:.1f} | ATR: {t1h['atr']:.{d}f}\n"
        f"[15M] Trend: {t15['trend']} | EMA20: {t15['e20']:.{d}f} | RSI: {t15['rsi']:.1f} | ATR: {t15['atr']:.{d}f}\n"
    )
    return {"text": text, "c15_ts": c15_ts, "offset": offset, "price": t15["p"]}


def evaluate_open_trades(history, market_map, now_ts):
    still_open = []
    updates = []
    for tr in history.get("open_trades", []):
        pair = tr.get("pair", "").upper()
        mdata = market_map.get(pair)
        if not mdata:
            still_open.append(tr)
            continue

        offset = mdata["offset"]
        entry, sl, tp = float(tr["entry"]), float(tr["sl"]), float(tr["tp"])
        action = tr["action"].upper()
        rr = float(tr.get("rr") or 2.0)
        d = ASSETS[pair]["digits"]

        outcome = None
        for ts, _, h, l, _ in mdata["c15_ts"]:
            if ts <= tr.get("ts", 0):
                continue
            hi, lo = h + offset, l + offset
            if action == "BUY":
                if lo <= sl:
                    outcome = "LOSS"
                    break
                if hi >= tp:
                    outcome = "WIN"
                    break
            elif action == "SELL":
                if hi >= sl:
                    outcome = "LOSS"
                    break
                if lo <= tp:
                    outcome = "WIN"
                    break

        if outcome == "WIN":
            history["stats"]["wins"] += 1
            history["stats"]["net_r"] = round(history["stats"]["net_r"] + rr, 2)
            tr["result"] = f"WIN (+{rr:.1f}R)"
            history["closed_trades"].append(tr)
            updates.append(f"✅ **TP HIT (WIN +{rr:.1f}R):** {pair} {action} @ `{entry:.{d}f}` → TP `{tp:.{d}f}`")
        elif outcome == "LOSS":
            history["stats"]["losses"] += 1
            history["stats"]["net_r"] = round(history["stats"]["net_r"] - 1.0, 2)
            tr["result"] = "LOSS (-1.0R)"
            history["closed_trades"].append(tr)
            updates.append(f"❌ **SL HIT (LOSS -1.0R):** {pair} {action} @ `{entry:.{d}f}` → SL `{sl:.{d}f}`")
        elif now_ts - tr.get("ts", now_ts) > 48 * 3600:
            history["stats"]["expired"] += 1
            tr["result"] = "EXPIRED (48h)"
            history["closed_trades"].append(tr)
            updates.append(f"⏱️ **EXPIRED (48h):** {pair} {action} @ `{entry:.{d}f}` (neither SL nor TP hit)")
        else:
            live_p = mdata["price"]
            risk_dist = abs(entry - sl)
            fl_r = ((live_p - entry) if action == "BUY" else (entry - live_p)) / risk_dist if risk_dist > 1e-9 else 0.0
            updates.append(
                f"🟡 **ACTIVE:** {pair} {action} @ `{entry:.{d}f}` | Live: `{live_p:.{d}f}` ({fl_r:+.2f}R) | SL `{sl:.{d}f}` | TP `{tp:.{d}f}`"
            )
            still_open.append(tr)

    history["open_trades"] = still_open
    history["closed_trades"] = history["closed_trades"][-50:]
    return updates


def format_scorecard(history, updates):
    st = history["stats"]
    w, l = st["wins"], st["losses"]
    total = w + l
    wr = (w / total * 100.0) if total > 0 else 0.0
    net_r = st["net_r"]
    header = f"🏆 **Wins:** {w} | ❌ **Losses:** {l} | 🎯 **Win Rate:** {wr:.1f}% | 📈 **Net:** {net_r:+.1f}R"
    if updates:
        return header + "\n" + "\n".join(updates)
    return header + "\n• *Abhi koi pichli active trade tracked nahi hai (agla APPROVED signal khud track hoga).*"


def safe_float(val):
    try:
        if val is None or val == "":
            return None
        return float(str(val).replace("$", "").replace(",", "").strip())
    except Exception:
        return None


def main():
    now = datetime.now(PKT)
    now_ts = int(time.time())
    now_str = now.strftime("%a %d %b %Y — %I:%M %p PKT")
    news_text, news_danger = fetch_usd_news(now)

    market_map = {}
    for k in ("GOLD", "SILVER"):
        res = load_asset_data(k)
        if res:
            market_map[k] = res

    if not market_map:
        post_discord(f"⚠️ **Trading Alert ({now_str})**: Market feed temporarily unavailable.")
        return

    # 1) Evaluate previous open trades first
    history = load_history()
    trade_updates = evaluate_open_trades(history, market_map, now_ts)
    scorecard_text = format_scorecard(history, trade_updates)

    market_text = "\n".join(v["text"] for v in market_map.values())
    rollover_warning = (
        "NOTE: Near 3:00-4:30 AM PKT daily rollover/open window where spreads widen. "
        "Recommend LIMIT ORDER or waiting until 4:30 AM PKT."
        if (now.hour == 3 or (now.hour == 4 and now.minute < 35))
        else "Normal session liquidity window."
    )
    news_rule = (
        "CRITICAL: High-Impact USD news is within 90 minutes! You MUST set action to NO TRADE until news passes."
        if news_danger
        else "No imminent red USD news in the next 90 minutes."
    )

    p1 = (
        "You are an institutional Gold (XAU/USD) and Silver (XAG/USD) analyst advising a trader on MT5 who DOES NOT read charts manually.\n"
        f"Current Time: {now_str}. {rollover_warning}\n"
        f"News Status: {news_rule}\n"
        f"Account Balance: ${ACCOUNT_BALANCE:.2f} | Target Risk Per Trade: ${RISK_USD:.2f}.\n"
        "Strict Rules: Pick AT MOST ONE pair (GOLD or SILVER, NEVER both). Minimum 1:2 Risk-to-Reward. Hold > 5 minutes.\n"
        "If Daily/4H/1H conflict, news danger is active, or setup is choppy, set action to 'NO TRADE'.\n\n"
        f"LIVE MARKET DATA:\n{market_text}\n\n"
        "Return strict JSON with EXACT keys:\n"
        '{"action": "BUY or SELL or NO TRADE", "pair": "GOLD or SILVER or NONE", '
        '"order_type": "Market Now or Limit Order or Wait", '
        '"entry": 0.0, "sl": 0.0, "tp": 0.0, '
        '"why": "2 short crisp lines explaining setup", '
        '"urdu_instruction": "2-3 simple lines in Roman Urdu telling exact MT5 steps"}'
    )
    s1 = ask_groq_json(p1)

    p2 = (
        "You are a strict Risk Manager auditing a proposed Gold/Silver trade.\n"
        f"News Status: {news_rule}\n"
        "Reject if news danger is active, stop-loss is too tight (<1x 15m ATR), counter-trend on 4H, or R:R < 1.8.\n\n"
        f"LIVE DATA:\n{market_text}\n\nPROPOSAL:\n{json.dumps(s1)}\n\n"
        "Return strict JSON with EXACT keys:\n"
        '{"verdict": "APPROVED or REJECTED", "confidence": "1-10", '
        '"risk_warning": "1 short line", '
        '"urdu_decision": "2 clear lines in Roman Urdu: trade lagayen ya intezar karein"}'
    )
    s2, auditor = ask_auditor_json(p2)

    action = str(s1.get("action", "NO TRADE")).upper().strip()
    pair = str(s1.get("pair", "NONE")).upper().strip()
    if "GOLD" in pair or "XAU" in pair:
        pair = "GOLD"
    elif "SILVER" in pair or "XAG" in pair:
        pair = "SILVER"
    else:
        pair = "NONE"

    verdict = str(s2.get("verdict", "REJECTED")).upper().strip()
    if news_danger:
        action = "NO TRADE"
        verdict = "REJECTED"

    entry, sl, tp = safe_float(s1.get("entry")), safe_float(s1.get("sl")), safe_float(s1.get("tp"))
    lot_str = "N/A"
    rr_val = 0.0
    valid_levels = False

    if action in ("BUY", "SELL") and pair in ASSETS and None not in (entry, sl, tp):
        if (action == "BUY" and sl < entry < tp) or (action == "SELL" and tp < entry < sl):
            valid_levels = True
            sl_dist = abs(entry - sl)
            tp_dist = abs(tp - entry)
            rr_val = round(tp_dist / sl_dist, 2) if sl_dist > 1e-9 else 0.0
            raw_lot = RISK_USD / (sl_dist * ASSETS[pair]["contract"])
            lot_calc = max(0.01, round(raw_lot, 2))
            actual_risk = lot_calc * sl_dist * ASSETS[pair]["contract"]
            lot_str = f"`{lot_calc:.2f}` lot *(Est. Risk: ~${actual_risk:.1f} | R:R 1:{rr_val:.1f})*"

    # Record APPROVED valid signal for automatic future Win/Loss tracking
    tracked_note = ""
    if valid_levels and "APPROVED" in verdict:
        already = any(
            t["pair"] == pair and t["action"] == action and (now_ts - t.get("ts", 0)) < 4 * 3600
            for t in history["open_trades"]
        )
        if not already:
            history["open_trades"].append({
                "id": now.strftime("%Y-%m-%d_%H%M"),
                "time_pkt": now_str,
                "ts": now_ts,
                "pair": pair,
                "action": action,
                "entry": entry,
                "sl": sl,
                "tp": tp,
                "rr": rr_val,
            })
            tracked_note = "\n📌 *Signal Auto-Tracker mein save ho gaya — agle alert mein TP/SL result khud update hoga.*"

    save_history(history)

    d = ASSETS[pair]["digits"] if pair in ASSETS else 2
    entry_s = f"`{entry:.{d}f}`" if entry is not None and valid_levels else "N/A"
    sl_s = f"`{sl:.{d}f}`" if sl is not None and valid_levels else "N/A"
    tp_s = f"`{tp:.{d}f}`" if tp is not None and valid_levels else "N/A"

    msg = (
        f"🔔 **GOLD & SILVER AUTO ALERT — {now_str}**\n"
        f"💼 Account: **${ACCOUNT_BALANCE:,.0f}** | Target Risk: **${RISK_USD:,.0f}**\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"📊 **AUTO WIN/LOSS SCORECARD**\n{scorecard_text}\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"📰 **Today's High-Impact USD News (Auto-Checked)**\n{news_text}\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"📈 **Trade Plan (Groq Analyst)**\n"
        f"• **ACTION:** `{action}` | **PAIR:** `{pair}` | **ORDER:** {s1.get('order_type', 'Wait')}\n"
        f"• **ENTRY:** {entry_s} | **SL:** {sl_s} | **TP:** {tp_s}\n"
        f"• **VERIFIED LOT SIZE:** {lot_str}\n"
        f"• **WHY:** {s1.get('why', '')}\n"
        f"• **URDU STEPS:** {s1.get('urdu_instruction', '')}\n\n"
        f"🛡️ **Risk Check ({auditor})**\n"
        f"• **FINAL VERDICT:** `{verdict}` | **CONFIDENCE:** `{s2.get('confidence', 'N/A')}/10`\n"
        f"• **WARNING:** {s2.get('risk_warning', '')}\n"
        f"• **URDU DECISION:** {s2.get('urdu_decision', '')}{tracked_note}\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"⚠️ *Hamesha Stop-Loss zaroor lagayein aur trade ko 1 minute se pehle close na karein.*"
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
