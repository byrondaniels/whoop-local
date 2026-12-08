"""Daily metrics computed locally from the band's per-second data (source 'local').

A "day" is the date you woke up. Its sleep is the main sleep ending that day, its recovery is
scored from that sleep, and its strain runs from that wake-up to the next main sleep.

Definitions (chosen to match how the protocol library validated against WHOOP):
  resting HR   mean heart rate over the main sleep, less a small calibrated offset
  HRV          RMSSD over the main sleep's beat-to-beat intervals, less a small calibrated offset
  resp. rate   median breaths/min from beat-to-beat intervals in the main sleep
  skin temp    mean over the main sleep;  blood oxygen: mean of the band's measurement windows
  sleep        the band's own sleep/wake flag, shifted to WHOOP's timing; asleep = 93 % of time in bed
  strain       0-21, from minutes in each heart-rate zone, with a curve fitted on your WHOOP
               workouts (cardio load only: lifting reads low)
  recovery     personal logistic model fitted on the WHOOP export: how unusual tonight's HRV and
               resting HR are against your last 21 nights, plus sleep performance
"""
import datetime as dt
import json
import math
import os
import sys
from statistics import median

import store

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "vendor", "wearable5.0", "python"))

from whoop5.experimental import respiratory_rate, sleep_periods, spo2_windows  # noqa: E402

BASELINE_NIGHTS = 21
MIN_HISTORY = 7
DEBT_CAP_MIN = 127.8
MAIN_SLEEP_MIN_S = 3 * 3600

# Calibrated against WHOOP on the seven nights of 2026-11-30 .. 2026-12-06 (band data re-read from
# the strap, WHOOP values from the export). Seven nights is a small sample: recheck with more.
CAL = {
    "sleep_gap_s": 1800,       # band sleep flags closer than this are one sleep
    "onset_shift_s": -14 * 60,  # the band's sleep flag starts a median 14 min after WHOOP's onset
    "wake_shift_s": -6 * 60,    # and ends a median 6 min after WHOOP's wake
    "asleep_fraction": 0.93,   # WHOOP's asleep time / time in bed
    "rhr_offset": -1.9,        # mean sleeping heart rate minus this matches WHOOP's resting HR (r 0.98)
    "hrv_step_fraction": 0.35,  # drop beat-to-beat changes above 35 % of the interval as artefacts
    "hrv_offset": -2.5,        # whole-night RMSSD minus this matches WHOOP's HRV (mean error 5.8 ms on 21 nights)
}


def night_rmssd(rr_ms: list):
    """RMSSD over the whole night. A fixed 200 ms artefact limit clips real variation when HRV is
    this high, so the limit scales with the interval instead."""
    rr = [x for x in rr_ms if 300 <= x <= 2200]
    d = [b - a for a, b in zip(rr, rr[1:]) if abs(b - a) < CAL["hrv_step_fraction"] * a]
    return math.sqrt(sum(x * x for x in d) / len(d)) if len(d) >= 200 else None


# ---------- score formulas ----------

def strain_need_min(day_strain: float) -> float:
    if not day_strain or day_strain <= 0:
        return 0.0
    return 25995.162137 * day_strain ** 0.728090984 * math.exp(0.167421361 * day_strain) / 60000


def sleep_performance(asleep_min: float, need_min: float) -> float:
    if not asleep_min or not need_min:
        return None
    return max(0.0, min(100.0, 94.81929 - 4.67893 * (asleep_min / need_min) ** -2.88390))


ZONE_EDGES = (40, 60, 70, 80, 90)  # percent of heart-rate reserve; zones 1-5 start at these


def zone_minutes(second_hr: list, rest: float, hr_max: float) -> list:
    """Minutes in zones 1-5 from per-second heart rates, by heart-rate reserve."""
    z = [0] * 6
    span = max(1.0, hr_max - rest)
    for h in second_hr:
        z[sum((h - rest) / span * 100 >= e for e in ZONE_EDGES)] += 1
    return [v / 60 for v in z[1:]]


def strain_from_zones(model: dict, zone_min: list, below_min: float = 0.0) -> float:
    """0-21 strain: zone minutes weighted into one load, then a saturating curve."""
    load = sum(w * m for w, m in zip(model["weights"], zone_min)) + model["below"] * below_min
    return 21 * (1 - math.exp(-model["k"] * load ** model["b"])) if load > 0 else 0.0


def fit_strain(db, holdout: int = 150) -> dict:
    """Fit the strain curve on WHOOP's own workouts (minutes per heart-rate zone -> WHOOP's strain).
    The reported error is on the most recent `holdout` workouts, fitted without them."""
    import numpy as np
    rows = [dict(r) for r in db.execute(
        "SELECT * FROM workouts WHERE source = 'whoop' AND strain IS NOT NULL AND z1 IS NOT NULL ORDER BY start")]
    if len(rows) < holdout + 100:
        return {"fitted": False, "workouts": len(rows)}
    dur = np.array([(r["end"] - r["start"]) / 60 for r in rows])
    zones = np.array([[r[f"z{k}"] for k in range(1, 6)] for r in rows]) / 100 * dur[:, None]
    below, y = dur - zones.sum(1), np.array([r["strain"] for r in rows])

    def f(p, zm, b0):
        load = zm @ np.exp(p[:5]) + np.exp(p[5]) * b0
        return 21 * (1 - np.exp(-np.exp(p[6]) * load ** np.exp(p[7])))

    def fit(zm, b0, yy):
        p = np.r_[np.log([1, 2, 4, 8, 16]), np.log(.05), np.log(.05), np.log(.6)]
        for _ in range(300):
            jac = np.zeros((len(yy), 8))
            for k in range(8):
                d = np.zeros(8)
                d[k] = 1e-4
                jac[:, k] = (f(p + d, zm, b0) - f(p - d, zm, b0)) / 2e-4
            step = np.linalg.lstsq(jac.T @ jac + 1e-3 * np.eye(8), jac.T @ (yy - f(p, zm, b0)), rcond=None)[0]
            p = p + np.clip(step, -.5, .5)
        return p

    c = len(y) - holdout
    p = fit(zones[:c], below[:c], y[:c])
    err = np.abs(y[c:] - f(p, zones[c:], below[c:]))
    lifting = [e for r, e in zip(rows[c:], y[c:] - f(p, zones[c:], below[c:])) if r["name"] == "Weightlifting"]
    report = {"fitted": True, "workouts": len(rows), "holdout_workouts": holdout,
              "holdout_mean_error": float(err.mean()), "holdout_within_1": float((err <= 1).mean()),
              "weightlifting_reads_low_by": float(np.mean(lifting)) if lifting else None}
    p = fit(zones, below, y)
    store.set_setting(db, "strain_model", json.dumps({
        "weights": [float(v) for v in np.exp(p[:5])], "below": float(np.exp(p[5])),
        "k": float(np.exp(p[6])), "b": float(np.exp(p[7]))}))
    store.set_setting(db, "strain_fit", json.dumps(report))
    # personal maximum heart rate for the zones: the 98th percentile of WHOOP's daily maxima
    maxima = sorted(r["max_hr"] for r in db.execute("SELECT max_hr FROM days WHERE source='whoop' AND max_hr IS NOT NULL"))
    if maxima:
        store.set_setting(db, "max_hr", str(maxima[int(0.98 * (len(maxima) - 1))]))
    db.commit()
    return report


def day_strain(minute_hr: list) -> float:
    """Fallback when no personal strain model has been fitted."""
    load = sum(math.exp(0.065 * (h - 100)) for h in minute_hr if h >= 94)
    return min(21.0, 0.78115 * load ** 0.40855) if load > 0 else 0.0


def _sd(values: list) -> float:
    m = sum(values) / len(values)
    return math.sqrt(sum((v - m) ** 2 for v in values) / len(values))


def _features(history: list, hrv: float, rhr: float, sp: float) -> list:
    """How unusual tonight is against the last three weeks: HRV and resting HR as z-scores
    (HRV on a log scale), sleep performance as tens of points from its own mean."""
    logs = [math.log(h["hrv"]) for h in history]
    rhrs = [h["rhr"] for h in history]
    base_sp = sum(h["sleep_perf"] for h in history) / len(history)
    return [1.0, (math.log(hrv) - sum(logs) / len(logs)) / (_sd(logs) or 0.1),
            (rhr - sum(rhrs) / len(rhrs)) / (_sd(rhrs) or 1.0), (sp - base_sp) / 10]


def recovery_score(weights: list, history: list, hrv, rhr, sp):
    history = [h for h in history if h.get("hrv") and h.get("rhr") and h.get("sleep_perf") is not None]
    if None in (hrv, rhr, sp) or hrv <= 0 or len(history) < MIN_HISTORY:
        return None
    return _predict(weights, _features(history[-BASELINE_NIGHTS:], hrv, rhr, sp))


def _solve(a: list, b: list) -> list:
    """Solve a small linear system by Gaussian elimination with partial pivoting."""
    n = len(b)
    m = [row[:] + [b[i]] for i, row in enumerate(a)]
    for c in range(n):
        p = max(range(c, n), key=lambda r: abs(m[r][c]))
        m[c], m[p] = m[p], m[c]
        for r in range(c + 1, n):
            f = m[r][c] / m[c][c]
            for k in range(c, n + 1):
                m[r][k] -= f * m[c][k]
    x = [0.0] * n
    for r in range(n - 1, -1, -1):
        x[r] = (m[r][n] - sum(m[r][k] * x[k] for k in range(r + 1, n))) / m[r][r]
    return x


def _least_squares(xs: list, ys: list) -> list:
    n = len(xs[0])
    a = [[sum(x[i] * x[j] for x in xs) for j in range(n)] for i in range(n)]
    return _solve(a, [sum(x[i] * y for x, y in zip(xs, ys)) for i in range(n)])


def _predict(w: list, x: list) -> float:
    return 100 / (1 + math.exp(-max(-30.0, min(30.0, sum(a * b for a, b in zip(w, x))))))


def _fit_logistic(xs: list, ys: list) -> list:
    """Least squares on the logit for a start, then Gauss-Newton on the error in recovery points."""
    w = _least_squares(xs, [math.log(min(99.0, max(1.0, y)) / (100 - min(99.0, max(1.0, y)))) for y in ys])
    n = len(w)
    for _ in range(40):
        jtj = [[1e-6 * (i == j) for j in range(n)] for i in range(n)]
        jtr = [0.0] * n
        for x, y in zip(xs, ys):
            p = _predict(w, x)
            g = p * (100 - p) / 100
            for i in range(n):
                jtr[i] += g * x[i] * (y - p)
                for j in range(n):
                    jtj[i][j] += g * g * x[i] * x[j]
        w = [a + b for a, b in zip(w, _solve(jtj, jtr))]
    return w


def fit_recovery(db, block: int = 90) -> dict:
    """Fit the recovery model on WHOOP's own days. The reported error comes from three separate
    blocks of `block` nights, each predicted by a model fitted without that block. The stored
    weights are then fitted on every night."""
    rows = [dict(r) for r in db.execute(
        "SELECT date, recovery, hrv, rhr, sleep_perf FROM days WHERE source = 'whoop' AND recovery IS NOT NULL "
        "AND hrv IS NOT NULL AND rhr IS NOT NULL AND sleep_perf IS NOT NULL ORDER BY date")]
    xs, ys = [], []
    for i, r in enumerate(rows):
        hist = rows[max(0, i - BASELINE_NIGHTS):i]
        if len(hist) < MIN_HISTORY:
            continue
        xs.append(_features(hist, r["hrv"], r["rhr"], r["sleep_perf"]))
        ys.append(r["recovery"])
    n = len(xs)
    if n < 4 * block:
        return {"fitted": False, "nights": n}
    err = []
    for k in range(3):
        lo, hi = n - (k + 1) * block, n - k * block
        w = _fit_logistic(xs[:lo] + xs[hi:], ys[:lo] + ys[hi:])
        err += [abs(_predict(w, x) - y) for x, y in zip(xs[lo:hi], ys[lo:hi])]
    report = {"fitted": True, "nights": n, "holdout_nights": len(err),
              "holdout_mean_error": sum(err) / len(err),
              "holdout_within_5": sum(e <= 5 for e in err) / len(err),
              "holdout_within_10": sum(e <= 10 for e in err) / len(err)}
    store.set_setting(db, "recovery_weights", json.dumps(_fit_logistic(xs, ys)))
    store.set_setting(db, "recovery_fit", json.dumps(report))
    # baseline sleep need: what WHOOP asked for once debt and the previous day's strain are taken out
    needs = []
    whoop = [dict(r) for r in db.execute(
        "SELECT sleep_need_min, sleep_debt_min, strain FROM days WHERE source = 'whoop' ORDER BY date")]
    for prev, cur in zip(whoop, whoop[1:]):
        if cur["sleep_need_min"] and cur["sleep_debt_min"] is not None:
            needs.append(cur["sleep_need_min"] - cur["sleep_debt_min"] - strain_need_min(prev["strain"] or 0))
    if needs:
        store.set_setting(db, "sleep_baseline_min", str(median(needs[-90:])))
    db.commit()
    return report


# ---------- per-night and per-day computation ----------

def _local_date(unix_s: int) -> str:
    return dt.datetime.fromtimestamp(unix_s).strftime("%Y-%m-%d")


def _records(db, start: int, end: int) -> list:
    out = []
    for r in db.execute("SELECT * FROM samples WHERE unix_s >= ? AND unix_s <= ? ORDER BY unix_s", (start, end)):
        b = r["spo2"]
        out.append({"layout": 18, "unix_s": r["unix_s"], "heart_rate": r["hr"], "rr_ms": json.loads(r["rr"] or "[]"),
                    "skin_temp_c": r["skin_temp_c"], "spo2_byte_82": b,
                    "spo2_percent": b if b is not None and 70 <= b <= 100 else None, "band_state": r["band_state"]})
    return out


def night_metrics(inside: list) -> dict:
    hrs = [r["heart_rate"] for r in inside if r["heart_rate"] and 25 <= r["heart_rate"] <= 230]
    all_rr = [x for r in inside for x in r["rr_ms"]]
    hrv = night_rmssd(all_rr)
    rates = [w["breaths_per_min"] for w in respiratory_rate(all_rr) if w["breaths_per_min"] is not None]
    temps = [r["skin_temp_c"] for r in inside if r["skin_temp_c"]]
    spo2 = [w["spo2_percent"] for w in spo2_windows(inside) if w["spo2_percent"] is not None]
    return {"rhr": sum(hrs) / len(hrs) + CAL["rhr_offset"] if len(hrs) >= 1800 else None,
            "hrv": hrv + CAL["hrv_offset"] if hrv is not None else None,
            "resp_rate": median(rates) if rates else None,
            "skin_temp_c": sum(temps) / len(temps) if temps else None,
            "spo2": sum(spo2) / len(spo2) if spo2 else None}


def _history(db, before_date: str) -> list:
    """Earlier days, local values preferred and WHOOP's used where there is no local day."""
    rows = {}
    for r in db.execute("SELECT * FROM days WHERE date < ? ORDER BY date, source DESC", (before_date,)):
        rows[r["date"]] = dict(r)  # 'whoop' sorts first, 'local' overwrites it
        if r["source"] == "local" and (r["hrv"] is None or r["rhr"] is None):
            w = db.execute("SELECT * FROM days WHERE date = ? AND source = 'whoop'", (r["date"],)).fetchone()
            if w:
                rows[r["date"]] = dict(w)
    return [rows[d] for d in sorted(rows)]


def steps_on(db, date: str):
    """Steps taken on a local calendar date. The band's counter restarts at odd times, so add up its rises."""
    import datetime as dt
    start = int(dt.datetime.combine(dt.date.fromisoformat(date), dt.time()).timestamp())
    before = db.execute("SELECT steps FROM samples WHERE unix_s < ? AND unix_s >= ? AND steps IS NOT NULL "
                        "ORDER BY unix_s DESC LIMIT 1", (start, start - 3600)).fetchone()
    prev, total, seen = (before[0] if before else None), 0, False
    for (s,) in db.execute("SELECT steps FROM samples WHERE unix_s >= ? AND unix_s < ? AND steps IS NOT NULL "
                           "ORDER BY unix_s", (start, start + 86400)):
        if prev is not None:
            total += s - prev if s >= prev else s
        prev, seen = s, True
    return total if seen else None


def compute_days(db, since: int = None) -> list:
    """Recompute local days from samples at or after `since` (default: everything)."""
    span = db.execute("SELECT MIN(unix_s) lo, MAX(unix_s) hi FROM samples").fetchone()
    if span["lo"] is None:
        return []
    lo, hi = max(span["lo"], since or 0), span["hi"]
    records = _records(db, lo, hi)
    periods = sleep_periods(records, max_gap_s=CAL["sleep_gap_s"])
    main = {}
    for p in periods:
        if p["duration_s"] < MAIN_SLEEP_MIN_S:
            continue
        d = _local_date(p["offset_unix"])
        if d not in main or p["duration_s"] > main[d]["duration_s"]:
            main[d] = p
    naps = [p for p in periods if p not in main.values()]
    weights = json.loads(store.get_setting(db, "recovery_weights", "null"))
    baseline_need = float(store.get_setting(db, "sleep_baseline_min", "480"))
    strain_model = json.loads(store.get_setting(db, "strain_model", "null"))
    hr_max = float(store.get_setting(db, "max_hr", "190"))
    dates = sorted(main)
    done = []
    for i, date in enumerate(dates):
        p = main[date]
        inside = [r for r in records if p["onset_unix"] <= r["unix_s"] <= p["offset_unix"]]
        v = night_metrics(inside)
        history = _history(db, date)
        prev = history[-1] if history else {}
        debt = 0.0
        if prev.get("sleep_need_min") and prev.get("asleep_min"):
            debt = max(0.0, min(DEBT_CAP_MIN, 0.5 * (prev["sleep_need_min"] - prev["asleep_min"])))
        nap_min = sum(CAL["asleep_fraction"] * n["duration_s"] / 60 for n in naps
                      if prev.get("sleep_wake") and prev["sleep_wake"] < n["onset_unix"] < p["onset_unix"])
        onset, wake = p["onset_unix"] + CAL["onset_shift_s"], p["offset_unix"] + CAL["wake_shift_s"]
        in_bed = (wake - onset) / 60
        asleep = CAL["asleep_fraction"] * in_bed
        need = max(60.0, baseline_need + debt + strain_need_min(prev.get("strain") or 0) - nap_min)
        v.update(sleep_onset=onset, sleep_wake=wake, in_bed_min=in_bed, asleep_min=asleep,
                 awake_min=in_bed - asleep, sleep_need_min=need, sleep_debt_min=debt,
                 sleep_perf=sleep_performance(asleep, need))
        if weights:
            v["recovery"] = recovery_score(weights, history, v["hrv"], v["rhr"], v["sleep_perf"])
        # the waking day: from this wake-up to the next main sleep (or the newest data)
        end = main[dates[i + 1]]["onset_unix"] if i + 1 < len(dates) else min(hi, p["offset_unix"] + 30 * 3600)
        awake = [r for r in records if p["offset_unix"] < r["unix_s"] <= end]
        minutes = {}
        for r in awake:
            if r["heart_rate"] and 25 <= r["heart_rate"] <= 230:
                minutes.setdefault(r["unix_s"] // 60, []).append(r["heart_rate"])
        minute_hr = [sum(m) / len(m) for m in minutes.values()]
        if minute_hr:
            seconds = [r["heart_rate"] for r in awake if r["heart_rate"] and 25 <= r["heart_rate"] <= 230]
            rest = v["rhr"] or (history[-1].get("rhr") if history else None) or 50
            zones = zone_minutes(seconds, rest, hr_max)
            v.update({f"z{k + 1}_min": z for k, z in enumerate(zones)})
            strain = strain_from_zones(strain_model, zones) if strain_model else day_strain(minute_hr)
            v.update(strain=strain, max_hr=max(max(m) for m in minutes.values()),
                     avg_hr=sum(minute_hr) / len(minute_hr))
        cycle = [r for r in records if p["onset_unix"] <= r["unix_s"] <= end]
        v["coverage"] = len(cycle) / max(1, end - p["onset_unix"] + 1)
        store.put_day(db, date, "local", v)
        db.commit()
        done.append(date)
    return done


# ---------- activities ----------

ACT = {"hrr_high": 0.30,   # a minute counts as active at this share of heart-rate reserve ...
       "hrr_walk": 0.25,   # ... or at this share while the band's own flag says walking or running
       "moving": 0.6,      # share of the minute's seconds flagged walk/run
       "gap_min": 5,       # active minutes closer than this are one activity
       "min_min": 10,      # shortest activity kept
       "min_strain": 3.5}  # weakest activity kept (WHOOP's own auto-detected ones start near 4)


def detect_activities(db) -> list:
    """Find activities in the band data and store them as workouts with source 'local'.

    WHOOP detects workouts in its app, not on the band, so this is our own rule: stretches of
    raised heart rate, or of walking/running with a moderately raised heart rate, outside sleep.
    Each gets strain and minutes per heart-rate zone from the same rules as the day. Settings were
    chosen on 34 WHOOP-logged workouts (Nov 16 to Dec 5 2026); 33 were found.
    """
    import numpy as np
    rows = db.execute("SELECT unix_s, hr, activity, band_state FROM samples WHERE hr BETWEEN 25 AND 230 ORDER BY unix_s").fetchall()
    db.execute("DELETE FROM workouts WHERE source = 'local'")
    model = json.loads(store.get_setting(db, "strain_model", "null"))
    if len(rows) < 600 or not model:
        db.commit()
        return []
    t = np.array([r[0] for r in rows])
    hr = np.array([r[1] for r in rows], float)
    moving = np.array([r[2] in ("walk", "run") for r in rows], float)
    asleep = np.array([r[3] == "SLEEP" for r in rows], float)
    minute, first, count = np.unique(t // 60, return_index=True, return_counts=True)
    per_min = lambda x: np.add.reduceat(x, first) / count  # noqa: E731
    hr_max = float(store.get_setting(db, "max_hr", "190"))
    resting = {r["date"]: r["rhr"] for r in db.execute("SELECT date, rhr FROM days WHERE source = 'local' AND rhr IS NOT NULL")}
    fallback = sorted(resting.values())[len(resting) // 2] if resting else 50
    rest = np.array([resting.get(_local_date(int(m) * 60), fallback) for m in minute])
    smooth = lambda x: np.convolve(x, np.ones(3) / 3, "same")  # noqa: E731
    hrr, mov = smooth((per_min(hr) - rest) / (hr_max - rest)), smooth(per_min(moving))
    active = ((hrr >= ACT["hrr_high"]) | ((mov >= ACT["moving"]) & (hrr >= ACT["hrr_walk"]))) & (per_min(asleep) < 0.5)
    spans = []
    for i in np.flatnonzero(active):
        if spans and minute[i] - spans[-1][1] <= ACT["gap_min"] + 1:
            spans[-1][1] = minute[i]
        else:
            spans.append([minute[i], minute[i]])
    out = []
    for a, b in spans:
        if b - a + 1 < ACT["min_min"]:
            continue
        inside = (t >= a * 60) & (t < (b + 1) * 60)
        beats = hr[inside]
        zones = zone_minutes(list(beats), resting.get(_local_date(int(a) * 60), fallback), hr_max)
        dur_min = len(beats) / 60
        strain = strain_from_zones(model, zones, max(0.0, dur_min - sum(zones)))
        if strain < ACT["min_strain"]:
            continue
        w = {"start": int(a) * 60, "end": int(b + 1) * 60, "strain": strain, "max_hr": float(beats.max()),
             "avg_hr": float(beats.mean()), "zones_min": zones}
        db.execute("INSERT OR REPLACE INTO workouts (start, end, source, name, strain, max_hr, avg_hr, z1, z2, z3, z4, z5) "
                   "VALUES (?, ?, 'local', 'Activity', ?, ?, ?, ?, ?, ?, ?, ?)",
                   [w["start"], w["end"], strain, w["max_hr"], w["avg_hr"]] + [100 * z / dur_min for z in zones])  # percent, like the export
        out.append(w)
    db.commit()
    return out


def compare(db) -> list:
    """Days that have both a local and a WHOOP row: the check on how close the local numbers are."""
    out = []
    for r in db.execute(
            "SELECT l.date, l.recovery lr, w.recovery wr, l.hrv lh, w.hrv wh, l.rhr lrhr, w.rhr wrhr, l.strain ls, "
            "w.strain ws, l.asleep_min la, w.asleep_min wa, l.resp_rate lrr, w.resp_rate wrr, l.skin_temp_c lt, "
            "w.skin_temp_c wt FROM days l JOIN days w ON l.date = w.date AND w.source = 'whoop' "
            "WHERE l.source = 'local' ORDER BY l.date"):
        out.append(dict(r))
    return out


if __name__ == "__main__":
    db = store.connect()
    print("recovery model:", fit_recovery(db))
    print("strain model:", fit_strain(db))
    print("local days computed:", compute_days(db))
    for row in compare(db):
        print(row)
