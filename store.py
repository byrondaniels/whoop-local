"""SQLite store for the local WHOOP pipeline."""
import os
import sqlite3

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DB = os.path.join(HERE, "data", "whoop.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS samples (          -- one row per second, decoded from the band's history
    unix_s INTEGER PRIMARY KEY,
    hr INTEGER, rr TEXT, skin_temp_c REAL, spo2 INTEGER,
    steps INTEGER, accel_g REAL, band_state TEXT, activity TEXT
);
CREATE TABLE IF NOT EXISTS events (
    unix_s INTEGER, name TEXT, payload TEXT, PRIMARY KEY (unix_s, name)
);
CREATE TABLE IF NOT EXISTS ingested_files (path TEXT PRIMARY KEY, frames INTEGER, samples INTEGER, at REAL);
CREATE TABLE IF NOT EXISTS days (             -- one row per day (the date you woke up) and source
    date TEXT, source TEXT,                   -- source: 'whoop' (export) or 'local' (computed here)
    recovery REAL, rhr REAL, hrv REAL, skin_temp_c REAL, spo2 REAL, resp_rate REAL,
    strain REAL, max_hr REAL, avg_hr REAL, kcal REAL,
    sleep_onset INTEGER, sleep_wake INTEGER, in_bed_min REAL, asleep_min REAL,
    sleep_need_min REAL, sleep_perf REAL, sleep_debt_min REAL,
    light_min REAL, deep_min REAL, rem_min REAL, awake_min REAL,
    coverage REAL,                            -- local only: share of the day's seconds with data
    PRIMARY KEY (date, source)
);
CREATE TABLE IF NOT EXISTS workouts (
    start INTEGER, end INTEGER, source TEXT, name TEXT, strain REAL, kcal REAL, max_hr REAL, avg_hr REAL,
    z1 REAL, z2 REAL, z3 REAL, z4 REAL, z5 REAL, PRIMARY KEY (start, source)
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
"""

DAY_COLUMNS = ["recovery", "rhr", "hrv", "skin_temp_c", "spo2", "resp_rate", "strain", "max_hr", "avg_hr", "kcal",
               "sleep_onset", "sleep_wake", "in_bed_min", "asleep_min", "sleep_need_min", "sleep_perf",
               "sleep_debt_min", "light_min", "deep_min", "rem_min", "awake_min", "coverage"]
ZONE_COLUMNS = [f"z{k}_min" for k in range(1, 6)]
DAY_COLUMNS += ZONE_COLUMNS


def connect(path: str = DEFAULT_DB) -> sqlite3.Connection:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.executescript(SCHEMA)
    have = {r["name"] for r in db.execute("PRAGMA table_info(days)")}
    for c in ZONE_COLUMNS:  # minutes in heart-rate zones 1-5 over the waking day (local days only)
        if c not in have:
            db.execute(f"ALTER TABLE days ADD COLUMN {c} REAL")
    return db


def put_day(db, date: str, source: str, values: dict) -> None:
    cols = [c for c in DAY_COLUMNS if c in values]
    db.execute(
        f"INSERT OR REPLACE INTO days (date, source, {', '.join(cols)}) VALUES (?, ?, {', '.join('?' * len(cols))})",
        [date, source] + [values[c] for c in cols])


def get_setting(db, key: str, default=None):
    row = db.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(db, key: str, value: str) -> None:
    db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (key, value))
