"""Decode downloaded frame files (data/history/*.jsonl, data/frames.jsonl) into the database.

Per-second history records (R18) become rows in `samples`; band events become rows in `events`.
Files already ingested are skipped unless they have grown.
"""
import glob
import json
import os
import sys
import time

import store

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "vendor", "wearable5.0", "python"))

from whoop5.decode import decode_frame  # noqa: E402


def ingest_file(db, path: str) -> dict:
    frames = samples = events = bad = 0
    with open(path) as f:
        for line in f:
            try:
                d = decode_frame(bytes.fromhex(json.loads(line)["hex"]))
            except Exception:  # noqa: BLE001  (a torn or unknown frame stays on disk, undecoded)
                bad += 1
                continue
            frames += 1
            if d.get("layout") == 18 and d.get("record") == "biometric_summary" and d.get("unix_s"):
                db.execute("INSERT OR REPLACE INTO samples VALUES (?,?,?,?,?,?,?,?,?)", (
                    d["unix_s"], d.get("heart_rate"), json.dumps(d.get("rr_ms") or []), d.get("skin_temp_c"),
                    d.get("spo2_byte_82"), d.get("step_counter"), d.get("dynamic_accel_g"), d.get("band_state"),
                    d.get("activity_class")))
                samples += 1
            elif d.get("packet_type") == 48 and d.get("unix_s"):
                db.execute("INSERT OR IGNORE INTO events VALUES (?,?,?)",
                           (d["unix_s"], d.get("event_name"), json.dumps(d.get("payload") or {})))
                events += 1
    db.execute("INSERT OR REPLACE INTO ingested_files VALUES (?,?,?,?)", (path, frames, samples, time.time()))
    db.commit()
    return {"file": os.path.basename(path), "frames": frames, "samples": samples, "events": events, "bad": bad}


def ingest_all(db, folder: str = None) -> list:
    folder = folder or os.path.join(HERE, "data")
    paths = sorted(glob.glob(os.path.join(folder, "history", "*.jsonl"))) + glob.glob(os.path.join(folder, "frames.jsonl"))
    done = {r["path"]: r["at"] for r in db.execute("SELECT path, at FROM ingested_files")}
    out = []
    for p in paths:
        if "sync_log" in p or (p in done and os.path.getmtime(p) <= done[p]):
            continue
        out.append(ingest_file(db, p))
    return out


if __name__ == "__main__":
    for row in ingest_all(store.connect()):
        print(row)
