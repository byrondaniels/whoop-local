"""Import the official WHOOP data export (CSV files) as source 'whoop'.

  import_export.py [folder with physiological_cycles.csv, workouts.csv]
"""
import csv
import datetime as dt
import os
import sys

import store

HERE = os.path.dirname(os.path.abspath(__file__))


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _time(text: str, tz: str):
    """Export times are local wall-clock with a 'UTC-06:00' style offset column."""
    if not text:
        return None
    sign = -1 if "-" in tz[3:] else 1
    hh, mm = tz[4:].split(":") if len(tz) > 4 else ("0", "0")
    offset = dt.timezone(sign * dt.timedelta(hours=int(hh), minutes=int(mm)))
    return int(dt.datetime.strptime(text, "%Y-%m-%d %H:%M:%S").replace(tzinfo=offset).timestamp())


def import_folder(db, folder: str) -> dict:
    days = workouts = 0
    with open(os.path.join(folder, "physiological_cycles.csv"), newline="") as f:
        for r in csv.DictReader(f):
            wake = r["Wake onset"] or r["Cycle start time"]
            date = wake[:10]  # the day you woke up into
            g = lambda k: _num(r.get(k))  # noqa: E731
            store.put_day(db, date, "whoop", {
                "recovery": g("Recovery score %"), "rhr": g("Resting heart rate (bpm)"),
                "hrv": g("Heart rate variability (ms)"), "skin_temp_c": g("Skin temp (celsius)"),
                "spo2": g("Blood oxygen %"), "resp_rate": g("Respiratory rate (rpm)"), "strain": g("Day Strain"),
                "max_hr": g("Max HR (bpm)"), "avg_hr": g("Average HR (bpm)"), "kcal": g("Energy burned (cal)"),
                "sleep_onset": _time(r["Sleep onset"], r["Cycle timezone"]),
                "sleep_wake": _time(r["Wake onset"], r["Cycle timezone"]),
                "in_bed_min": g("In bed duration (min)"), "asleep_min": g("Asleep duration (min)"),
                "sleep_need_min": g("Sleep need (min)"), "sleep_perf": g("Sleep performance %"),
                "sleep_debt_min": g("Sleep debt (min)"), "light_min": g("Light sleep duration (min)"),
                "deep_min": g("Deep (SWS) duration (min)"), "rem_min": g("REM duration (min)"),
                "awake_min": g("Awake duration (min)")})
            days += 1
    path = os.path.join(folder, "workouts.csv")
    if os.path.exists(path):
        with open(path, newline="") as f:
            for r in csv.DictReader(f):
                tz = r["Cycle timezone"]
                start = _time(r["Workout start time"], tz)
                if start is None:
                    continue
                g = lambda k: _num(r.get(k))  # noqa: E731
                db.execute("INSERT OR REPLACE INTO workouts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                    start, _time(r["Workout end time"], tz), "whoop", r["Activity name"], g("Activity Strain"),
                    g("Energy burned (cal)"), g("Max HR (bpm)"), g("Average HR (bpm)"), g("HR Zone 1 %"),
                    g("HR Zone 2 %"), g("HR Zone 3 %"), g("HR Zone 4 %"), g("HR Zone 5 %")))
                workouts += 1
    db.commit()
    return {"days": days, "workouts": workouts}


if __name__ == "__main__":
    folder = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "export", "data")
    print(import_folder(store.connect(), folder))
