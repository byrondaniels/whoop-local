"""End-to-end check on made-up data: build fake band frames for a few days with known heart rate,
beat intervals and sleep times, run them through ingest and metrics in a throwaway database,
and confirm the pipeline recovers the values that were put in.

  tests/synthetic.py <empty working folder>
"""
import datetime as dt
import json
import math
import os
import random
import struct
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "vendor", "wearable5.0", "python"))

import import_export  # noqa: E402
import ingest  # noqa: E402
import metrics  # noqa: E402
import store  # noqa: E402
from whoop5 import synth  # noqa: E402

work = sys.argv[1]
os.makedirs(os.path.join(work, "history"), exist_ok=True)
random.seed(7)

# three nights: 23:00 -> 07:00, starting 2027-01-10 (after the export ends, so only local rows exist)
start = int(dt.datetime(2027, 1, 10, 12, 0).timestamp())
end = start + 3 * 86400
truth = {}
with open(os.path.join(work, "history", "frames-synth.jsonl"), "w") as f:
    beat_at = float(start)  # time of the next heartbeat while asleep
    for t in range(start, end):
        local = dt.datetime.fromtimestamp(t)
        asleep = local.hour >= 23 or local.hour < 7
        workout = local.hour == 17
        if asleep:
            # 44 bpm with a 14/min breathing wobble and beat-to-beat jitter, emitted in true beat time
            rrs = []
            beat_at = max(beat_at, float(t))
            while beat_at < t + 1:
                rr = int(60000 / 44 + 60 * math.sin(2 * math.pi * 14 / 60 * beat_at) + random.gauss(0, 30))
                rrs.append(rr)
                beat_at += rr / 1000
            hr, rrs, state = 44, tuple(rrs), 0x20
        else:
            hr = 150 if workout else 62 + int(8 * math.sin(t / 900))
            rrs, state = (int(60000 / hr),), 0x00
        fill = {22: bytes([hr, len(rrs)]), 73: struct.pack("<H", 3410 if asleep else 3300),
                81: bytes([state, 96 if asleep and (t // 60) % 20 == 0 and t % 60 < 30 else 0])}
        for i, v in enumerate(rrs):
            fill[24 + 2 * i] = struct.pack("<H", v)
        f.write(json.dumps({"hex": synth.record(18, 124, fill, index=t - start, unix=t).hex(), "t": t}) + "\n")

db = store.connect(os.path.join(work, "test.db"))
print("export:", import_export.import_folder(db, os.path.join(HERE, "export", "data")))
print("fit:", {k: round(v, 3) if isinstance(v, float) else v for k, v in metrics.fit_recovery(db).items()})
print("strain fit:", metrics.fit_strain(db))
print("ingest:", ingest.ingest_all(db, work))
print("days:", metrics.compute_days(db))
ok = True
for r in db.execute("SELECT * FROM days WHERE source = 'local' ORDER BY date"):
    r = dict(r)
    print({k: (round(v, 1) if isinstance(v, float) else v) for k, v in r.items() if v is not None})
    checks = {"in bed ~488 min": abs(r["in_bed_min"] - 488) < 10, "resting HR ~42": abs(r["rhr"] - 41.9) < 2,
              "resp ~14": abs(r["resp_rate"] - 14) < 1, "skin temp 34.1": abs(r["skin_temp_c"] - 34.1) < 0.05,
              "spo2 96": abs(r["spo2"] - 96) < 0.5, "hrv present": r["hrv"] and 20 < r["hrv"] < 250,
              "recovery 1-99": r["recovery"] is not None and 1 <= r["recovery"] <= 99,
              "strain from 1h at 150": r["date"] == "2027-01-13" or 5 < r["strain"] < 21}
    for name, passed in checks.items():
        if not passed:
            ok = False
            print("   FAIL:", name)
print("ALL CHECKS PASSED" if ok else "SOME CHECKS FAILED")
sys.exit(0 if ok else 1)
