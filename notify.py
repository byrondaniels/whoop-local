"""Send the morning summary to Telegram.

  notify.py --dry-run     print the message, send nothing
  notify.py               send the latest day's summary (once per day unless --force)
  notify.py --evening     send today's activities and heart-rate zones (once per day unless --force)
  notify.py --test        send a short test message

Reads TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID from ~/whoop/.env (KEY=value lines) or the environment.
"""
import json
import os
import sys
import urllib.parse
import urllib.request

import dashboard
import store

HERE = os.path.dirname(os.path.abspath(__file__))


def config() -> dict:
    cfg = {k: os.environ[k] for k in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID") if k in os.environ}
    path = os.path.join(HERE, ".env")
    if os.path.exists(path):
        for line in open(path):
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.strip().split("=", 1)
                cfg.setdefault(k.strip(), v.strip().strip('"').strip("'"))
    return cfg


def _hm(minutes) -> str:
    return "–" if minutes is None else f"{int(minutes // 60)}h {int(round(minutes % 60)):02d}m"


def _delta(value, history: list, fmt) -> str:
    """Difference from the 30-day average, e.g. ' (+4 ms)'."""
    past = [v for v in history if v is not None]
    if value is None or len(past) < 7:
        return ""
    diff = value - sum(past) / len(past)
    return f" ({'+' if diff >= 0 else '−'}{fmt(abs(diff))})"


def summary(db) -> tuple:
    """Recovery, resting HR, sleep and HRV, each with its difference from the 30-day average."""
    days = [d for d in dashboard.merged_days(db) if d["source"]]
    if not days:
        return None, "No data yet."
    d, hist = days[-1], days[-31:-1]
    past = lambda k: [h.get(k) for h in hist]  # noqa: E731
    rec = d.get("recovery")
    mark = "⚪" if rec is None else "🟢" if rec >= 67 else "🟡" if rec >= 34 else "🔴"
    lines = [f"{mark} Recovery {'–' if rec is None else round(rec)}%{_delta(rec, past('recovery'), lambda x: f'{x:.0f}')}"]
    if d.get("rhr") is not None:
        lines.append(f"RHR {round(d['rhr'])} bpm{_delta(d['rhr'], past('rhr'), lambda x: f'{x:.0f}')}")
    if d.get("asleep_min") is not None:
        lines.append(f"Sleep {_hm(d['asleep_min'])}{_delta(d['asleep_min'], past('asleep_min'), _hm)}")
    if d.get("hrv") is not None:
        lines.append(f"HRV {round(d['hrv'])} ms{_delta(d['hrv'], past('hrv'), lambda x: f'{x:.0f}')}")
    lines.append("vs 30-day average")
    lines += alerts(d, hist)
    import datetime as dt
    if dt.date.fromisoformat(d["date"]).weekday() == 6 or "--weekly" in sys.argv:  # Sunday: add the week in review
        lines += weekly(days[:-1])
    return d["date"], "\n".join(lines)


def weekly(days: list) -> list:
    """Zone minutes for the last 7 days against the average of earlier weeks, and one or two things to work on."""
    zk = [f"z{k}_min" for k in range(1, 6)]
    total = lambda w: [sum(d.get(k) or 0 for d in w) for k in zk]  # noqa: E731
    has = lambda w: sum(1 for d in w if d.get("z1_min") is not None)  # noqa: E731
    week, earlier = days[-7:], [days[i - 7:i] for i in range(len(days) - 7, 6, -7)][:8]
    earlier = [w for w in earlier if has(w) >= 6]
    if has(week) < 5:
        return []
    now = total(week)
    base = [sum(col) / len(col) for col in zip(*map(total, earlier))] if earlier else None
    diff = lambda i: "" if base is None else f" ({'+' if now[i] >= base[i] else '−'}{abs(round(now[i] - base[i]))})"  # noqa: E731
    out = ["", "Zone minutes this week" + (f" (vs {len(earlier)}-week average)" if base else ""),
           " · ".join(f"Z{i + 1} {round(now[i])}{diff(i)}" for i in range(5))]
    tips = []
    slept = [d for d in week if d.get("asleep_min") and d.get("sleep_need_min")]
    if slept:
        short = sum(d["sleep_need_min"] - d["asleep_min"] for d in slept) / len(slept)
        if short >= 30:
            tips.append(f"sleep ran {_hm(short)} a night under what you needed, so get to bed earlier")
    beds = [((d["sleep_onset"] - 43200) % 86400) / 60 for d in week if d.get("sleep_onset")]  # minutes after noon
    if len(beds) >= 5:
        mean = sum(beds) / len(beds)
        spread = (sum((b - mean) ** 2 for b in beds) / len(beds)) ** 0.5
        if spread >= 45:
            tips.append(f"bedtime moved around by about {round(spread)} min, so keep it steadier")
    recs = [d["recovery"] for d in week if d.get("recovery") is not None]
    low_recovery = recs and sum(recs) / len(recs) < 50
    if low_recovery:
        tips.append(f"recovery averaged {round(sum(recs) / len(recs))}%, so take an easier week")
    if base and not low_recovery:
        easy, hard = now[1] + now[2], now[3] + now[4]
        if easy < 0.75 * (base[1] + base[2]) and base[1] + base[2] >= 20:
            tips.append(f"zone 2–3 time was {round(base[1] + base[2] - easy)} min below normal, so add a steady cardio session")
        elif hard < 0.5 * (base[3] + base[4]) and base[3] + base[4] >= 10:
            tips.append("there was little zone 4–5 work, so add one hard session")
    if tips:
        text = "; ".join(tips[:2])
        out.append("Next week: " + text[0].upper() + text[1:] + ".")
    else:
        out.append("Next week: nothing stands out; keep doing what you did.")
    return out


# key, name, unit, decimals, direction worth a warning (+1 high, -1 low), smallest change that counts
WATCH = [("rhr", "Resting HR", " bpm", 0, 1, 4), ("hrv", "HRV", " ms", 0, -1, 20), ("resp_rate", "Breathing rate", "/min", 1, 1, 0.7),
         ("skin_temp_c", "Skin temperature", " °C", 1, 1, 0.8), ("spo2", "Blood oxygen", "%", 0, -1, 3)]
ALERT_SD = 2.5  # and at least this many standard deviations from the 30-day average


def alerts(d: dict, hist: list) -> list:
    """One line per reading that is well outside your own 30-day range in the direction that matters."""
    out = []
    for key, name, unit, dec, bad, least in WATCH:
        past = [h.get(key) for h in hist if h.get(key) is not None]
        v = d.get(key)
        if v is None or len(past) < 14:
            continue
        mean = sum(past) / len(past)
        sd = (sum((x - mean) ** 2 for x in past) / (len(past) - 1)) ** 0.5
        if (v - mean) * bad >= max(least, ALERT_SD * sd):
            out.append(f"⚠️ {name} {v:.{dec}f}{unit} is {'high' if bad > 0 else 'low'} for you (30-day average {mean:.{dec}f})")
    return out


def evening(db) -> tuple:
    """Today's detected activities with minutes in each heart-rate zone, and the day's totals."""
    import datetime as dt
    today = dt.date.today().isoformat()
    day = db.execute("SELECT * FROM days WHERE date = ? AND source = 'local'", (today,)).fetchone()
    since = day["sleep_wake"] if day and day["sleep_wake"] else int(dt.datetime.combine(dt.date.today(), dt.time()).timestamp())
    zones = lambda z: " · ".join(f"Z{k + 1} {round(m)}" for k, m in enumerate(z)) + " min"  # noqa: E731
    lines = [f"Today: strain {day['strain']:.1f}" if day and day["strain"] is not None else "Today"]
    acts = db.execute("SELECT * FROM workouts WHERE source = 'local' AND start >= ? ORDER BY start", (since,)).fetchall()
    for w in acts:
        mins = (w["end"] - w["start"]) / 60
        start = dt.datetime.fromtimestamp(w["start"]).strftime("%-I:%M %p")
        lines.append(f"\n{w['name']} {start} · {_hm(mins)} · strain {w['strain']:.1f} · avg {round(w['avg_hr'])} bpm")
        lines.append(zones([(w[f"z{k}"] or 0) / 100 * mins for k in range(1, 6)]))
    if not acts:
        lines.append("No activities detected.")
    if day and day["z1_min"] is not None:
        lines.append("\nWhole day: " + zones([day[f"z{k}_min"] or 0 for k in range(1, 6)]))
    newest = db.execute("SELECT MAX(unix_s) m FROM samples").fetchone()["m"]
    if newest and dt.datetime.now().timestamp() - newest > 3600:
        lines.append(f"\nBand last synced {dt.datetime.fromtimestamp(newest).strftime('%-I:%M %p')}; anything later is missing.")
    return today, "\n".join(lines)


def send(text: str) -> dict:
    cfg = config()
    if not cfg.get("TELEGRAM_BOT_TOKEN") or not cfg.get("TELEGRAM_CHAT_ID"):
        raise SystemExit("Telegram is not set up: put TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in ~/whoop/.env")
    data = urllib.parse.urlencode({"chat_id": cfg["TELEGRAM_CHAT_ID"], "text": text}).encode()
    url = f"https://api.telegram.org/bot{cfg['TELEGRAM_BOT_TOKEN']}/sendMessage"
    with urllib.request.urlopen(urllib.request.Request(url, data=data), timeout=20) as r:
        return json.load(r)


if __name__ == "__main__":
    db = store.connect()
    if "--test" in sys.argv:
        print("sent" if send("Band dashboard: Telegram is connected.").get("ok") else "failed")
        sys.exit(0)
    key = "last_evening" if "--evening" in sys.argv else "last_notified"
    date, text = evening(db) if "--evening" in sys.argv else summary(db)
    if "--dry-run" in sys.argv:
        print(text)
        sys.exit(0)
    if date and store.get_setting(db, key) == date and "--force" not in sys.argv:
        print("already sent for", date)
        sys.exit(0)
    if send(text).get("ok"):
        store.set_setting(db, key, date or "")
        db.commit()
        print("sent for", date)
