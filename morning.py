"""Morning job: wait for the band, sync it, rebuild everything and send the Telegram summary once.

Start it from a terminal that has Bluetooth permission (iTerm) and leave it running:

  nohup .venv/bin/python -u morning.py > data/morning.log 2>&1 &

From START_HOUR it tries a sync every few minutes. It sends the summary once a main sleep ending
today is in the data and at least AWAKE_MIN minutes of data follow the wake-up. It then keeps checking
until GIVE_UP_HOUR and sends an updated summary if the wake-up time moved (you went back to sleep),
the way WHOOP recalculates. If nothing worked by GIVE_UP_HOUR it says so on Telegram.

  --keep   pass --keep to sync.py (no WHOOP app to keep in step with)
"""
import datetime as dt
import os
import subprocess
import sys
import time

import notify
import store

HERE = os.path.dirname(os.path.abspath(__file__))
PY = os.path.join(HERE, ".venv", "bin", "python")
START_HOUR, GIVE_UP_HOUR, AWAKE_MIN, RETRY_S = 5, 13, 10, 300
RECHECK_S, CHANGED_MIN = 1200, 15  # after sending: keep checking, and send an update if the wake time moves


def log(*a):
    print(dt.datetime.now().strftime("%H:%M:%S"), *a, flush=True)


def wake_time(today: str):
    """Wake-up time of today's sleep once at least AWAKE_MIN minutes of data follow it, else None."""
    db = store.connect()
    day = db.execute("SELECT sleep_wake FROM days WHERE date = ? AND source = 'local'", (today,)).fetchone()
    newest = db.execute("SELECT MAX(unix_s) m FROM samples").fetchone()["m"]
    db.close()
    ok = day and day["sleep_wake"] and newest and newest - day["sleep_wake"] >= AWAKE_MIN * 60
    return day["sleep_wake"] if ok else None


def send_summary(prefix: str) -> bool:
    db = store.connect()
    date, text = notify.summary(db)
    ok = bool(notify.send(prefix + text).get("ok"))
    if ok:
        store.set_setting(db, "last_notified", date or "")
        db.commit()
    db.close()
    return ok


def main() -> int:
    keep = ["--keep"] if "--keep" in sys.argv else []
    target = dt.date.today() if dt.datetime.now().hour < GIVE_UP_HOUR else dt.date.today() + dt.timedelta(days=1)
    db = store.connect()
    done = store.get_setting(db, "last_notified") == target.isoformat()
    db.close()
    if done and target == dt.date.today():  # today's summary already went out; morning_loop.sh carries on
        log("already sent for", target)
        return 0
    if done:
        target += dt.timedelta(days=1)
    log("morning job armed for", target)
    sent_wake = None  # wake time the last message was based on
    while True:
        now = dt.datetime.now()
        if now.date() < target or now.hour < START_HOUR:
            time.sleep(120)
            continue
        if now.date() > target or now.hour >= GIVE_UP_HOUR:
            if sent_wake:
                return 0
            log("giving up")
            try:
                notify.send("Band summary: could not sync the band this morning (not in range of the Mac, "
                            "or held by the phone).")
            except BaseException as e:  # noqa: BLE001
                log("notify failed:", e)
            return 1
        r = subprocess.run([PY, "-u", os.path.join(HERE, "sync.py")] + keep, capture_output=True, text=True, cwd=HERE)
        log("sync exit", r.returncode, "|", " / ".join(r.stdout.strip().splitlines()[-3:]))
        if r.returncode == 0:
            b = subprocess.run([PY, os.path.join(HERE, "run.py"), "--publish"], capture_output=True, text=True, cwd=HERE)
            log("rebuild exit", b.returncode, "|", (b.stdout.strip().splitlines() or [""])[-1])
            wake = wake_time(target.isoformat()) if b.returncode == 0 else None
            if wake and (sent_wake is None or abs(wake - sent_wake) >= CHANGED_MIN * 60):
                try:
                    if send_summary("Updated (you slept more)\n" if sent_wake else ""):
                        log("sent, wake", dt.datetime.fromtimestamp(wake).strftime("%H:%M"))
                        sent_wake = wake
                except BaseException as e:  # noqa: BLE001
                    log("notify failed:", e)
            elif not wake:
                log("night not complete yet")
        time.sleep(RECHECK_S if sent_wake else RETRY_S)


if __name__ == "__main__":
    sys.exit(main())
