"""Send the morning summary to Telegram.

  notify.py --dry-run     print the message, send nothing
  notify.py               send the latest day's summary (once per day unless --force)
  notify.py --dry-run --weekly   preview with the Sunday section added
  notify.py --evening     send today's zone minutes and steps (add --dry-run to preview)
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
    """Sleep, resting HR and HRV, each with its difference from the 30-day average; warnings; on Sunday the week."""
    days = [d for d in dashboard.merged_days(db) if d["source"]]
    if not days:
        return None, "No data yet."
    d, hist = days[-1], days[-31:-1]
    past = lambda k: [h.get(k) for h in hist]  # noqa: E731
    lines = []
    if d.get("recovery") is not None:
        lines.append(f"Recovery {round(d['recovery'])}%{_delta(d['recovery'], past('recovery'), lambda x: f'{x:.0f}')}")
    if d.get("asleep_min") is not None:
        lines.append(f"Sleep {_hm(d['asleep_min'])}{_delta(d['asleep_min'], past('asleep_min'), _hm)}")
    if d.get("rhr") is not None:
        lines.append(f"RHR {round(d['rhr'])} bpm{_delta(d['rhr'], past('rhr'), lambda x: f'{x:.0f}')}")
    if d.get("hrv") is not None:
        lines.append(f"HRV {round(d['hrv'])} ms{_delta(d['hrv'], past('hrv'), lambda x: f'{x:.0f}')}")
    lines.append("vs 30-day average")
    lines += battery()
    lines += alerts(d, hist)
    import datetime as dt
    if dt.date.fromisoformat(d["date"]).weekday() == 6 or "--weekly" in sys.argv:  # Sunday: add the week in review
        week = weekly(days[:-1])
        if week:
            import healthspan
            week[-1:-1] = healthspan.line(db)  # just above the "Next week" line
        lines += week
    return d["date"], "\n".join(lines)


def battery() -> list:
    """Latest battery reading from the sync, with days left at the rate it has drained since the last charge."""
    path = os.path.join(HERE, "data", "battery.jsonl")
    if not os.path.exists(path):
        return []
    rows = [json.loads(line) for line in open(path) if line.strip()]
    if not rows:
        return []
    run = [rows[-1]]
    for r in reversed(rows[:-1]):  # walk back to the last charge
        if r["pct"] < run[0]["pct"] - 1:
            break
        run.insert(0, r)
    now, text = rows[-1]["pct"], f"Battery {round(rows[-1]['pct'])}%"
    days = (run[-1]["t"] - run[0]["t"]) / 86400
    if days >= 0.5 and run[0]["pct"] - now >= 2:
        left = now / ((run[0]["pct"] - now) / days)
        text += f" (about {left:.0f} day{'' if round(left) == 1 else 's'} left)" if left >= 1 else " (charge today)"
    elif now < 15:
        text += " (charge today)"
    return [text]


GUIDELINE_MIN = 150  # moderate-equivalent minutes a week


def weekly(days: list) -> list:
    """The week: zone minutes against earlier weeks and the activity guideline, bedtime regularity,
    the 30-day trend against three months ago, and one or two things to work on."""
    import datetime as dt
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
    out = ["", "Zone minutes this week" + (f" (vs {len(earlier)}-week average)" if base else "")]
    out += [f"Zone {i + 1}: {round(now[i])} min{diff(i)}" for i in range(5)]
    # Guideline: 150 moderate minutes a week, vigorous minutes counting double. By heart-rate reserve,
    # moderate is 40-59 % (zone 1) and vigorous is 60 % and up (zones 2-5).
    vigorous = sum(now[1:])
    out.append(f"Activity guideline: {round(now[0] + 2 * vigorous)} of {GUIDELINE_MIN} min "
               f"({round(now[0])} moderate + {round(vigorous)} vigorous counted double)")
    local = lambda t: dt.datetime.fromtimestamp(t)  # noqa: E731
    beds = [((local(d["sleep_onset"]).hour - 12) % 24) * 60 + local(d["sleep_onset"]).minute
            for d in week if d.get("sleep_onset")]  # minutes after local noon
    spread = None
    if len(beds) >= 4:
        mean = sum(beds) / len(beds)
        spread = (sum((b - mean) ** 2 for b in beds) / len(beds)) ** 0.5
        clock = dt.datetime(2000, 1, 1, 12) + dt.timedelta(minutes=mean)
        out.append(f"Bedtime: average {clock.strftime('%-I:%M %p')}, varied by ±{round(spread)} min")
    avg = lambda rows, k: (lambda v: sum(v) / len(v) if len(v) >= 14 else None)([r[k] for r in rows if r.get(k) is not None])  # noqa: E731
    trend = []
    for key, name, unit in (("rhr", "resting HR", " bpm"), ("hrv", "HRV", " ms")):
        recent, before = avg(days[-30:], key), avg(days[-120:-90], key)
        if recent is not None and before is not None:
            trend.append(f"{name} {round(recent)}{unit} ({'+' if recent >= before else '−'}{abs(round(recent - before))})")
    if trend:
        out.append("Last 30 days vs 3 months ago: " + ", ".join(trend))
    tips = []
    slept = [d for d in week if d.get("asleep_min") and d.get("sleep_need_min")]
    if slept:
        short = sum(d["sleep_need_min"] - d["asleep_min"] for d in slept) / len(slept)
        if short >= 30:
            tips.append(f"sleep ran {_hm(short)} a night under what you needed, so get to bed earlier")
    if spread is not None and spread >= 45:
        tips.append("bedtime moved around a lot, so keep it steadier")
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
    if now[0] + 2 * vigorous < GUIDELINE_MIN and not low_recovery:
        tips.insert(0, f"activity was {round(GUIDELINE_MIN - now[0] - 2 * vigorous)} min short of the guideline, so move more")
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
    """Today's minutes in each heart-rate zone (since waking) and steps (since midnight)."""
    import datetime as dt
    import metrics
    today = dt.date.today().isoformat()
    day = db.execute("SELECT * FROM days WHERE date = ? AND source = 'local'", (today,)).fetchone()
    lines = ["Today"]
    if day and day["z1_min"] is not None:
        lines += [f"Zone {k}: {round(day[f'z{k}_min'] or 0)} min" for k in range(1, 6)]
    else:
        lines.append("No heart-rate zone data for today.")
    steps = metrics.steps_on(db, today)
    if steps is not None:
        lines.append(f"Steps: {steps:,}")
    newest = db.execute("SELECT MAX(unix_s) m FROM samples").fetchone()["m"]
    if newest and dt.datetime.now().timestamp() - newest > 3600:
        lines.append(f"Band last synced {dt.datetime.fromtimestamp(newest).strftime('%-I:%M %p')}; anything later is missing.")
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
    evening_run = "--evening" in sys.argv
    key = "last_evening" if evening_run else "last_notified"
    date, text = evening(db) if evening_run else summary(db)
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
