# Local WHOOP 5.0 pipeline

Reads a WHOOP 5.0 band over Bluetooth from this Mac, with no WHOOP app, account or cloud, and turns
the data into daily recovery, sleep and strain numbers on a local dashboard.

Band: WHOOP 5.0, firmware 50.44.1.0. Built for one wearer: the calibration constants and fitted models are
personal, so treat the numbers as an example, not as something that transfers to another band or person.

Not affiliated with WHOOP. The protocol library in `vendor/wearable5.0` is a separate MIT-licensed project.

## Status (2026-12-06)

| Part | State |
|---|---|
| Pairing, hello, battery, history range, live heart rate (`session.py`) | Works on the real band |
| WHOOP export import, recovery model, metrics, dashboard | Works; checked on the real export and on made-up band data |
| History download and marker restore (`sync.py`) | Works on the real band, including re-reading already-synced history (`--back-hours`) |
| Local metrics on real nights | Calibrated against WHOOP on 21 nights (constants in `metrics.CAL`) |
| Dashboard on a home server, Telegram summary | Working (`run.py --publish`, `notify.py`) |
| Morning job (`morning.py`, kept running daily by `morning_loop.sh`) | Sends about 10 min after wake-up and sends an update if you slept on; update path not yet seen on a real morning |
| Activity detection and heart-rate zones (`metrics.detect_activities`) | Found 33 of 34 WHOOP-logged workouts (Nov 16 to Dec 5); also logs light walks WHOOP skipped |

## Setup

```
git clone --recurse-submodules <this repo>
python3 -m venv .venv && .venv/bin/pip install bleak numpy
```

`.env` (not committed) holds `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` and, for `run.py --publish`,
`WHOOP_PUBLISH_DEST` (an scp destination) and optional `WHOOP_PUBLISH_SSH_OPTS`.

## Everyday use

```
.venv/bin/python sync.py --plan     # how much is waiting on the band; downloads nothing
.venv/bin/python sync.py            # download, then restore the band's sync marker for the WHOOP app
.venv/bin/python sync.py --keep     # download and keep the marker advanced (after the membership ends)
.venv/bin/python run.py --open      # decode new downloads, recompute days, rebuild and open the dashboard
```

Bluetooth scripts need the terminal app to have Bluetooth permission (System Settings, Privacy & Security).

## Pairing the band to the Mac

The band keeps one pairing. Pairing the Mac takes it from the phone, and re-pairing in the WHOOP app
takes it back.

1. Force-close the WHOOP app or turn the phone's Bluetooth off in Settings. The band only advertises
   when the phone is not holding it.
2. Take the band off, wait for the green lights to go out, and tap the sensor fast until it flashes blue.
3. Run `.venv/bin/python session.py`. macOS shows a pairing request that must be approved within
   30 seconds; an unanswered request shows up in the script as "Authentication is insufficient".
4. To see what macOS is doing: `/usr/bin/log show --last 5m --predicate 'process == "bluetoothd"'`
   and look for `Stack.SMP` and `Server.LE.Security` lines.

## Files

| File | Purpose |
|---|---|
| `scan.py` | Passive scan; lists nearby devices and flags the band |
| `live_hr.py` | Reads only the open standard services (device info, battery) |
| `session.py` | Pairs if needed, then hello, battery, history range and live heart rate; read-only |
| `sync.py` | History download with marker restore |
| `store.py` | SQLite schema (`data/whoop.db`) |
| `import_export.py` | Loads the official WHOOP export from `export/data` as source `whoop` |
| `ingest.py` | Decodes downloaded frames into per-second `samples` and `events` |
| `metrics.py` | Daily metrics from samples as source `local`; definitions in its docstring |
| `dashboard.py` | Builds `dashboard/index.html` (self-contained, no network) |
| `run.py` | Runs import, ingest, metrics and dashboard in order |
| `notify.py` | Telegram messages: morning summary (with health alerts) and `--evening` activity summary; needs `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` in `.env` |
| `morning.py`, `evening.py`, `morning_loop.sh` | The two daily jobs (after wake-up, and 20:00) and the loop that keeps them running; restart the loop after a reboot |
| `tests/synthetic.py` | End-to-end check on made-up band data in a throwaway folder |
| `vendor/wearable5.0` | Protocol library (MIT): framing, decoders, experimental metrics |

Raw frames are kept untouched in `data/frames.jsonl` and `data/history/*.jsonl`; the database can
always be rebuilt from them.

## How the numbers are made

- Days from the WHOOP export are shown as WHOOP reported them.
- Local days are approximations. Recovery uses a logistic model fitted on the export (how unusual
  HRV and resting heart rate are against the last 21 nights, plus sleep performance). Across 270
  nights held out from the fit in three blocks, it was off by 5.4 points on average and within 10
  points on 86 % of nights.
- Strain uses minutes in each heart-rate zone and a curve fitted on 585 exported workouts (off by 1.0
  on 150 held-out workouts). It is cardio load only: weightlifting reads about 2.5 low. Whether the
  same curve holds for whole-day strain is unchecked until real band data overlaps WHOOP days.
- Pairing again after the phone has had the band: the Mac keeps stale keys ("Peer removed pairing
  information"). Forget the band in System Settings, Bluetooth, first.
- Activities are detected here, not by the band: stretches of raised heart rate, or of walking with a moderately
  raised heart rate (settings in `metrics.ACT`). Zones are 40/60/70/80/90 % of heart-rate reserve, max HR 192.
  Detected activities run about 20 % longer than WHOOP's and their strain reads about 1.6 off.
- Telegram is limited to two messages a day: the morning summary and the 20:00 activity summary. The only extras are a
  corrected morning summary if you slept on, and a note at 13:00 if the band could not be reached.
- Sunday's morning summary also carries the week's zone minutes against earlier weeks and one or two things to work on
  (`notify.weekly`; preview with `notify.py --dry-run --weekly`).
- Health alerts ride in the morning summary: a reading at least 2.5 SD and a minimum amount past the 30-day average
  (`notify.WATCH`). On the past year that fires on about 19 days.
- Sleep stages are not computed. Asleep time is taken as 93 % of time in bed.
- On the 21 calibration nights (Nov 16 to Dec 6) the local values differed from WHOOP's by, on average: resting HR 0.6 bpm,
  HRV 5.5 ms, respiratory rate 0.2, skin temp 0.1 C, asleep 26 min, strain 1.5, recovery 8.1.
- Re-reading old history: a far-back seek serves nothing in its first transfer on firmware 50.44.1.0;
  `sync.py` waits and opens a second transfer. About 160x realtime (7 days in 57 minutes).
- `metrics.compare()` lists days that have both local and WHOOP values; use it to check and tune the
  local numbers while the membership is still active.

## Safety rules

- Never send the commands the protocol schema marks destructive (firmware, reboot, trim, lock).
  `session.py` and `sync.py` assert on an allow-list.
- While the membership is active, a history download hides that data from the WHOOP app unless the
  marker is restored. `sync.py` restores it by default and says so loudly if it could not.
