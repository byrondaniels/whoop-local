"""Approximate "effective age", following the method in WHOOP's 2025 Healthspan white paper.

  healthspan.py          print the breakdown

Method (from the paper): each input is compared with a break-even target and turned into an all-cause
mortality hazard ratio; years added or removed = 10 x ln(hazard ratio), because mortality risk rises
about 10 % per year of age; the result is your actual age plus the sum over the inputs, on the last
six months of data. "Pace" repeats it on the last 30 days: 1 + 2 x (30-day years - 6-month years),
limited to -1..3, which is the paper's "projected age in six months" comparison.

The paper gives the break-even targets and some slopes but not WHOOP's full curves, nor the factors
it uses to stop overlapping inputs being counted twice. The curves below are taken from the studies
it cites, and no overlap correction is applied. VO2 max and lean body mass are left out (neutral).
So this follows WHOOP's logic but will not match WHOOP Age exactly.

Set BIRTH_DATE=YYYY-MM-DD in .env to get an age instead of only "years younger/older".
"""
import datetime as dt
import math

import dashboard
import metrics
import notify
import store

WINDOW_DAYS, RECENT_DAYS = 182, 30
STRENGTH = {"weightlifting", "powerlifting", "strength trainer", "functional fitness", "hiit", "yoga", "hot yoga",
            "pilates", "barre", "barre3", "f45 training", "barry's", "box fitness", "rucking", "solidcore"}

# Each curve: (value, ln hazard ratio) points, straight lines between, flat beyond the ends. 0 at the target.
CURVES = {
    # under 7 h: +12 % risk per hour short; 7-9 h: slight benefit; over 9 h: no effect (paper)
    "sleep_h": [(5, 0.227), (7, 0.0), (8, -0.04), (9, -0.04), (9.01, 0.0)],
    # break-even 70 %; most vs least regular sleepers differ by about a third in risk (Windred 2024)
    "consistency": [(30, 0.368), (70, 0.0), (95, -0.23)],
    # break-even 8,000 a day, flattening from about 10,000 (Paluch 2022, adults under 60)
    "steps": [(3500, 0.598), (5800, 0.087), (8000, 0.0), (10900, -0.157), (12000, -0.18)],
    # minutes a week in logged activities; break-even 100, benefit up to 600 (Arem 2015)
    "zone13": [(0, 0.26), (100, 0.0), (300, -0.13), (600, -0.17)],
    # break-even 10 min a week; 15-20 min a week is 18-24 % lower risk than none (Ahmadi 2022)
    "zone45": [(0, 0.128), (10, 0.0), (20, -0.108), (50, -0.303), (60, -0.32)],
    # break-even 40 min a week; best at 30-60 min, nothing more beyond (Momma 2022)
    "strength": [(0, 0.16), (40, 0.0), (60, -0.03)],
    # break-even 60 bpm (male); +9 % risk per 10 bpm (paper)
    "rhr": [(35, -0.215), (60, 0.0), (100, 0.345)],
}
NAMES = {"sleep_h": ("Sleep duration", "h a night", 1), "consistency": ("Sleep consistency", "%", 0),
         "steps": ("Steps", "a day", 0), "zone13": ("Zones 1–3 in activities", "min a week", 0),
         "zone45": ("Zones 4–5 in activities", "min a week", 0), "strength": ("Strength training", "min a week", 0),
         "rhr": ("Resting heart rate", "bpm", 0)}


def years(key: str, value) -> float:
    """Years added (+) or removed (-) by one input."""
    if value is None:
        return 0.0
    pts = CURVES[key]
    if value <= pts[0][0]:
        return 10 * pts[0][1]
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        if value <= x1:
            return 10 * (y0 + (y1 - y0) * (value - x0) / (x1 - x0))
    return 10 * pts[-1][1]


def consistency(days: list) -> list:
    """Per night, 0-100: how close bed and wake times are to the four nights before. The line was fitted
    to WHOOP's own exported sleep consistency (388 nights, typically within 2 points)."""
    tod = lambda t: ((dt.datetime.fromtimestamp(t).hour - 12) % 24) * 60 + dt.datetime.fromtimestamp(t).minute  # noqa: E731
    nights = [d for d in days if d.get("sleep_onset") and d.get("sleep_wake")]
    out = []
    for i in range(4, len(nights)):
        cur, prev = nights[i], nights[i - 4:i]
        diff = (sum(abs(tod(cur["sleep_onset"]) - tod(p["sleep_onset"])) for p in prev)
                + sum(abs(tod(cur["sleep_wake"]) - tod(p["sleep_wake"])) for p in prev)) / 4
        out.append((cur["date"], max(0.0, min(100.0, 98.6 - 0.187 * diff))))
    return out


def inputs(db, span: int) -> dict:
    """Average of each input over the last `span` days of data."""
    days = [d for d in dashboard.merged_days(db) if d["source"]]
    if not days:
        return {}
    end = dt.date.fromisoformat(days[-1]["date"])
    first = (end - dt.timedelta(days=span - 1)).isoformat()
    win = [d for d in days if d["date"] >= first]
    mean = lambda v: sum(v) / len(v) if v else None  # noqa: E731
    v = {"sleep_h": mean([d["asleep_min"] / 60 for d in win if d.get("asleep_min")]),
         "rhr": mean([d["rhr"] for d in win if d.get("rhr")]),
         "consistency": mean([c for date, c in consistency(days) if date >= first])}
    lo = dt.datetime.combine(dt.date.fromisoformat(first), dt.time()).timestamp()
    acts = [w for w in dashboard.all_workouts(db) if w["start"] >= lo]
    weeks = span / 7
    v["zone13"] = sum(sum(w["zones"][:3]) for w in acts) / weeks
    v["zone45"] = sum(sum(w["zones"][3:]) for w in acts) / weeks
    # strength needs WHOOP's activity labels, so only the part of the window that has them counts
    labelled = [w for w in dashboard.all_workouts(db) if w["source"] != "local"]
    if labelled and labelled[-1]["start"] > lo:
        v["strength"] = (sum((w["end"] - w["start"]) / 60 for w in labelled
                             if w["start"] >= lo and (w["name"] or "").lower() in STRENGTH)
                         / ((labelled[-1]["start"] - lo) / 86400 / 7))
    else:
        v["strength"] = None
    # steps come from the band itself, so only complete days this Mac has downloaded
    edge = db.execute("SELECT MIN(unix_s) lo, MAX(unix_s) hi FROM samples").fetchone()
    if edge["lo"]:
        d0, d1 = (dt.date.fromtimestamp(edge[k]) for k in ("lo", "hi"))
        dates = [(d0 + dt.timedelta(days=n)).isoformat() for n in range(1, (d1 - d0).days)]
        v["steps"] = mean([s for s in (metrics.steps_on(db, d) for d in dates if d >= first) if s])
    else:
        v["steps"] = None
    return v


def report(db) -> dict:
    long, recent = inputs(db, WINDOW_DAYS), inputs(db, RECENT_DAYS)
    if not long:
        return {}
    parts = {k: years(k, long.get(k)) for k in CURVES}
    total = sum(parts.values())
    recent_total = sum(years(k, recent.get(k)) for k in CURVES)
    out = {"inputs": long, "years": parts, "total": total,
           "pace": max(-1.0, min(3.0, 1 + 2 * (recent_total - total)))}
    born = notify.config().get("BIRTH_DATE")
    if born:
        out["actual"] = (dt.date.today() - dt.date.fromisoformat(born)).days / 365.25
        out["age"] = out["actual"] + total
    return out


def line(db) -> list:
    """One line for the Sunday message."""
    r = report(db)
    if not r:
        return []
    gap = f"{abs(r['total']):.1f} years {'younger' if r['total'] < 0 else 'older'} than your actual age"
    head = f"Approximate age: {r['age']:.1f} ({gap})" if "age" in r else f"Approximate age: {gap}"
    return [f"{head}, pace {r['pace']:.1f}x"]


if __name__ == "__main__":
    db = store.connect()
    r = report(db)
    for k, (name, unit, dec) in NAMES.items():
        v = r["inputs"].get(k)
        shown = "no data" if v is None else f"{v:,.{dec}f} {unit}"
        print(f"{name:26} {shown:20} {r['years'][k]:+.1f} years")
    print("VO2 max, lean body mass    not measured         +0.0 years")
    print("\n" + line(db)[0])
