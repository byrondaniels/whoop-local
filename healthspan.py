"""Approximate "effective age", following the method in WHOOP's 2025 Healthspan white paper.

  healthspan.py          print the breakdown

Method (from the paper): each input is compared with a break-even target and turned into an all-cause
mortality hazard ratio; years added or removed = 10 x ln(hazard ratio), because mortality risk rises
about 10 % per year of age; the result is your actual age plus the sum over the inputs, on the last
six months of data. "Pace" repeats it on the last 30 days: 1 + 2 x (30-day years - 6-month years),
limited to -1..3, which is the paper's "projected age in six months" comparison.

The paper gives the break-even targets and some slopes but not WHOOP's full curves, nor the factors
it uses to stop overlapping inputs being counted twice. The curves below started from the studies it
cites and were then adjusted to one person's breakdown in the WHOOP app, so they are a fit to a single
example, not WHOOP's curves. Lean body mass is left out (neutral). VO2 max is not measured: it is
whatever figure you enter.

In .env: BIRTH_DATE=YYYY-MM-DD gives an age instead of only "years younger/older"; VO2_MAX=<your last
known figure> adds the VO2 max input; STEPS_BEFORE=<steps a day> is the average to assume for days
before this Mac had the band. Targets are the paper's male ones.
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
# The healthy side of each curve was then scaled to one WHOOP app breakdown (a single person's values and
# the years the app gave each). The unhealthy side is still from the studies the paper cites, since that
# breakdown says nothing about it.
CURVES = {
    # under 7 h: +12 % risk per hour short; 7-9 h: slight benefit; over 9 h: no effect (paper)
    "sleep_h": [(5, 0.227), (7, 0.0), (7.25, 0.0), (8, -0.04), (9, -0.04), (9.01, 0.0)],
    # break-even 70 %; below: Windred 2024; above: 0.17 years a point (app)
    "consistency": [(30, 0.368), (70, 0.0), (100, -0.508)],
    # break-even 8,000 a day; below: Paluch 2022; above: 0.18 years per 1,000 steps up to 16,000 (app)
    "steps": [(3500, 0.598), (5800, 0.087), (8000, 0.0), (16000, -0.146)],
    # minutes a week in logged activities; break-even 100, benefit up to 600 (Arem 2015, scaled to the app)
    "zone13": [(0, 0.26), (100, 0.0), (300, -0.166), (600, -0.217)],
    # break-even 10 min a week, and still neutral at 14 (app); beyond that Ahmadi 2022
    "zone45": [(0, 0.128), (10, 0.0), (24, 0.0), (50, -0.2), (60, -0.22)],
    # break-even 40 min a week; full benefit by 2 h, nothing more beyond (paper; size from the app)
    "strength": [(0, 0.16), (40, 0.0), (120, -0.16)],
    # break-even 60 bpm (male); below: 0.12 years per bpm (app); above: +9 % risk per 10 bpm (paper)
    "rhr": [(30, -0.363), (60, 0.0), (100, 0.345)],
}
VO2_TARGET = [(20, 46), (25, 46), (30, 44), (35, 42), (40, 40), (45, 37), (50, 36), (55, 34), (60, 32),
              (65, 30), (70, 29), (75, 27), (80, 26), (85, 25), (90, 23), (95, 22), (100, 21)]  # male, paper figure 4
VO2_YEARS_PER_UNIT = 0.273  # from the same app breakdown; the paper's 13 % per 3.5 units would give 0.4


def vo2_years(vo2, age) -> float:
    """VO2 max is not measured here: it is the figure from .env (VO2_MAX), against the paper's target for your age."""
    if vo2 is None or age is None:
        return 0.0
    age = max(20, min(100, age))
    for (a0, t0), (a1, t1) in zip(VO2_TARGET, VO2_TARGET[1:]):
        if age <= a1:
            return -VO2_YEARS_PER_UNIT * (vo2 - (t0 + (t1 - t0) * (age - a0) / (a1 - a0)))
    return 0.0


NAMES = {"sleep_h": ("Sleep duration", "h a night", 1), "consistency": ("Sleep consistency", "%", 0),
         "steps": ("Steps", "a day", 0), "zone13": ("Zones 1–3 in activities", "min a week", 0),
         "zone45": ("Zones 4–5 in activities", "min a week", 0), "strength": ("Strength training", "min a week", 0),
         "rhr": ("Resting heart rate", "bpm", 0), "vo2": ("VO2 max (entered, not measured)", "ml/kg/min", 0)}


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
        got = [s for s in (metrics.steps_on(db, d) for d in dates if d >= first) if s]
        # days in the window from before this Mac had the band: the average the WHOOP app showed, if entered
        before = notify.config().get("STEPS_BEFORE")
        missing = max(0, (d0 - dt.date.fromisoformat(first)).days + 1) if before else 0
        v["steps"] = (sum(got) + missing * float(before or 0)) / (len(got) + missing) if got or missing else None
    else:
        v["steps"] = None
    return v


def report(db) -> dict:
    long, recent = inputs(db, WINDOW_DAYS), inputs(db, RECENT_DAYS)
    if not long:
        return {}
    cfg = notify.config()
    actual = (dt.date.today() - dt.date.fromisoformat(cfg["BIRTH_DATE"])).days / 365.25 if cfg.get("BIRTH_DATE") else None
    vo2 = float(cfg["VO2_MAX"]) if cfg.get("VO2_MAX") else None
    parts = {k: years(k, long.get(k)) for k in CURVES}
    parts["vo2"] = vo2_years(vo2, actual)  # a fixed figure, so it is the same in both windows and cancels in pace
    long["vo2"] = vo2 if actual is not None else None
    total = sum(parts.values())
    recent_total = sum(years(k, recent.get(k)) for k in CURVES) + parts["vo2"]
    out = {"inputs": long, "years": parts, "total": total,
           "pace": max(-1.0, min(3.0, 1 + 2 * (recent_total - total)))}
    if actual is not None:
        out["actual"], out["age"] = actual, actual + total
    return out


def line(db) -> list:
    """One line for the Sunday message."""
    r = report(db)
    if not r:
        return []
    gap = f"{abs(r['total']):.1f} years {'younger' if r['total'] < 0 else 'older'} than your actual age"
    head = f"Approximate age: {r['age']:.1f} ({gap})" if "age" in r else f"Approximate age: {gap}"
    return [head]


if __name__ == "__main__":
    db = store.connect()
    r = report(db)
    for k, (name, unit, dec) in NAMES.items():
        v = r["inputs"].get(k)
        shown = "no data" if v is None else f"{v:,.{dec}f} {unit}"
        print(f"{name:32} {shown:18} {r['years'][k]:+.1f} years")
    print(f"{'Lean body mass':32} {'not measured':18} +0.0 years")
    print("\n" + line(db)[0] + f"\nPace of aging {r['pace']:.1f}x (30 days against 6 months; jumpy, so not in the message)")
