"""Evening job: sync the band, rebuild, and send today's heart-rate zone minutes and steps on Telegram.

Run at about 20:00 (morning_loop.sh does). Tries the sync every few minutes until LAST_TRY, then sends
with whatever data there is; the message says so if the band could not be reached.

  --keep   pass --keep to sync.py
"""
import datetime as dt
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
PY = os.path.join(HERE, ".venv", "bin", "python")
LAST_TRY, RETRY_S = (21, 30), 300


def log(*a):
    print(dt.datetime.now().strftime("%H:%M:%S"), "evening:", *a, flush=True)


if __name__ == "__main__":
    keep = ["--keep"] if "--keep" in sys.argv else []
    while True:
        r = subprocess.run([PY, "-u", os.path.join(HERE, "sync.py")] + keep, capture_output=True, text=True, cwd=HERE)
        log("sync exit", r.returncode, "|", " / ".join(r.stdout.strip().splitlines()[-2:]))
        now = dt.datetime.now()
        if r.returncode == 0 or (now.hour, now.minute) >= LAST_TRY:
            break
        time.sleep(RETRY_S)
    b = subprocess.run([PY, os.path.join(HERE, "run.py"), "--publish"], capture_output=True, text=True, cwd=HERE)
    log("rebuild exit", b.returncode)
    n = subprocess.run([PY, os.path.join(HERE, "notify.py"), "--evening"], capture_output=True, text=True, cwd=HERE)
    log("notify:", n.stdout.strip(), n.stderr.strip()[-200:])
    sys.exit(n.returncode)
