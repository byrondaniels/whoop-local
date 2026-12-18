# whoop-local

Read a WHOOP 5.0 band over Bluetooth from a Mac, with no WHOOP app, account or cloud, and turn the
data into daily recovery, sleep, strain, detected activities and heart-rate zones on a local
dashboard, with two short Telegram messages a day.

Not affiliated with WHOOP. Built by one wearer for one band (WHOOP 5.0, firmware 50.44.1.0). It
works end to end for that band; nothing here has been tried on another band, firmware or person.
The protocol library in `vendor/wearable5.0` is a separate MIT-licensed project
([LeonardSEO/wearable5.0](https://github.com/LeonardSEO/wearable5.0)); this repository is the
pipeline built on top of it.

## What you get

- **History download** from the band: one record per second with heart rate, beat-to-beat intervals,
  skin temperature, blood oxygen, motion and the band's own sleep/wake flag.
- **Daily numbers**: recovery, HRV, resting heart rate, respiratory rate, skin temperature, blood
  oxygen, time asleep, sleep need and performance, day strain, minutes in heart-rate zones 1 to 5.
- **Detected activities**, each with duration, strain, average and maximum heart rate and zone minutes.
- **A dashboard**: one self-contained HTML file (light and dark), optionally copied to another machine.
- **Telegram**, twice a day: shortly after you wake, recovery, sleep, resting HR and HRV against your
  30-day average, the band's battery, a warning when a reading is far from your normal, and a weekly
  section on Sundays; at 8 PM, the day's minutes in each heart-rate zone and steps.

It is deliberately quiet: two messages a day, no streaks. Strain is on the dashboard but not pushed to you.

What it does not do: sleep stages, muscular strain, activity type (everything is "Activity"),
calories, alarms, or anything that writes settings to the band.

## Read this before you start

- **The band keeps one Bluetooth pairing.** Pairing it to the Mac takes it away from the phone, so the
  WHOOP app stops syncing until you pair the phone again (which takes it away from the Mac).
- **Downloading history normally hides it from the WHOOP app.** The band tracks what has been synced
  with a marker. `sync.py` puts the marker back after every download, so the app still receives the
  same data later. If it ever cannot, it says so loudly; do not open the WHOOP app until a later
  `sync.py` run reports the marker restored.
- **Some protocol commands are destructive** (firmware, reboot, erase, lock). The scripts never send
  them and assert on an allow-list of read and history commands.
- **The scores are approximations** fitted to one person's WHOOP history. Yours need your own export
  and your own calibration (below). Not medical advice.
- It is not known whether a band keeps recording after its membership ends.

## What you need

- A WHOOP 5.0 band. Other models use different protocols.
- A Mac with Bluetooth, within a few metres of the band when it syncs. Python 3.9 or newer.
- A terminal app with Bluetooth permission (System Settings, Privacy & Security, Bluetooth). Without
  it every script reports that Bluetooth is turned off.
- Your WHOOP data export, requested while you still have a membership (in the WHOOP app under
  More, App Settings, Data Export; a download link is emailed). Recovery, strain and activity
  detection are all fitted on it; without it you only get the raw nightly and daily readings.
- Optional: a Telegram account for the messages, and an always-on machine to host the dashboard.

## Setup

### 1. Install

```
git clone --recurse-submodules https://github.com/byrondaniels/whoop-local.git
cd whoop-local
python3 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r requirements.txt
```

### 2. Add your WHOOP export

Unpack the export so these files sit in `export/data/`: `physiological_cycles.csv`, `sleeps.csv`,
`workouts.csv`, `journal_entries.csv`. (If the download will not unzip, it may be gzip-wrapped: run
`gunzip` on it first, then `unzip`.) Then:

```
.venv/bin/python run.py --open
```

This imports the export, fits the recovery and strain models and opens the dashboard showing your
WHOOP history. No band is needed for this step.

### 3. Pair the band with the Mac

1. Force-close the WHOOP app or turn the phone's Bluetooth off. The band only advertises when the
   phone is not holding it. `.venv/bin/python scan.py` should then list it.
2. Take the band off, wait for the green lights to go out, and tap the sensor quickly and repeatedly
   until it flashes blue. This can take many taps.
3. Run `.venv/bin/python session.py`. macOS shows a pairing request that must be approved within 30
   seconds. The script then prints the band's hello, battery, stored-history range and a short run of
   live heart rate. It reads only.

### 4. Download history and build

```
.venv/bin/python sync.py --plan     # how much is waiting on the band; downloads nothing
.venv/bin/python sync.py            # download, then restore the band's sync marker
.venv/bin/python run.py --open      # decode, recompute days and activities, rebuild the dashboard
```

A download runs at about 160 times real time: a day takes roughly 9 minutes.

### 5. Calibrate against WHOOP (recommended while the membership is active)

The band keeps about three weeks of history, including what the WHOOP app has already synced.
Re-reading it gives you nights that have both band data and WHOOP's own scores:

```
.venv/bin/python sync.py --back-hours 500    # re-read about three weeks, then restore the marker
.venv/bin/python run.py
.venv/bin/python -c "import store, metrics; [print(dict(r)) for r in metrics.compare(store.connect())]"
```

Request a fresh export first so it covers those nights. `compare` prints, per day, the local value
and WHOOP's value side by side (keys starting `l` and `w`) for recovery, HRV, resting HR, strain,
asleep minutes, respiratory rate and skin temperature. Adjust the constants in `metrics.CAL`
(resting-HR offset, HRV offset, sleep-window shifts, asleep fraction) until the averages line up, and
rerun `run.py`. The values in the file are one person's and are only a starting point.

A long re-read can drop its Bluetooth link. Run the same command again: the original marker is
saved in `data/history/marker.json` before anything moves, and any later `sync.py` run finishes the
download and restores it. `backfill_retry.sh` is an example loop that retries until that is done.

### 6. Telegram (optional)

1. In Telegram, message `@BotFather`, send `/newbot`, and copy the token it gives you.
2. Open a chat with your new bot and press Start.
3. Find your chat id: open `https://api.telegram.org/bot<TOKEN>/getUpdates` in a browser and read
   `chat.id` from the reply.
4. Create `.env` in the repository folder (it is not committed) and `chmod 600 .env`:

```
TELEGRAM_BOT_TOKEN=123456:ABC...
TELEGRAM_CHAT_ID=123456789
```

5. `.venv/bin/python notify.py --test` sends a test message. `notify.py --dry-run` prints the morning
   summary without sending; add `--weekly` to preview the Sunday section.

### 7. Run it every day

From a terminal that has Bluetooth permission:

```
nohup ./morning_loop.sh >> data/morning.log 2>&1 &
```

- **Morning** (from 05:00): syncs every few minutes, and sends the summary about 10 minutes after a
  wake-up shows in the data. If you fall back asleep it sends one corrected summary. If the band
  cannot be reached by 13:00 it says so.
- **Sunday**: the morning summary also carries the week's zone minutes against earlier weeks, progress
  against the activity guideline (150 moderate minutes, vigorous counting double), bedtime regularity,
  the 30-day resting HR and HRV against three months ago, and one or two things to work on.

The loop does not survive a reboot; start it again afterwards. The band must be in range of the Mac
and not held by the phone in the morning. Once your membership has ended, add `--keep`
(`./morning_loop.sh --keep`) so the marker is left advanced and each sync only fetches new data.

### 8. Host the dashboard elsewhere (optional)

`run.py --publish` copies `dashboard/index.html` with `scp`. Set the destination in `.env`:

```
WHOOP_PUBLISH_DEST=myserver:path/to/site/index.html
WHOOP_PUBLISH_SSH_OPTS=-o HostName=192.0.2.10
```

Serve that folder with anything, for example `python3 -m http.server 8790`. The page is a single
file with no external requests. It has no password, so keep it on your own network.

## Everyday commands

```
.venv/bin/python sync.py --plan     # what is waiting on the band
.venv/bin/python sync.py            # download and restore the marker (membership active)
.venv/bin/python sync.py --keep     # download and leave the marker advanced (membership ended)
.venv/bin/python run.py --open      # rebuild everything and open the dashboard
.venv/bin/python run.py --publish   # rebuild and copy the dashboard to the server
```

## How the numbers are made

| Number | Method | How close to WHOOP (one wearer) |
|---|---|---|
| Sleep window | The band's own sleep flag, flags closer than 30 minutes merged, small fixed shifts at each end | Asleep time within 26 min on average over 21 nights; most nights within a few minutes, two were over two hours short |
| Asleep time | 93 % of time in bed | as above |
| Resting HR | Mean heart rate during the main sleep, minus an offset | 0.6 bpm |
| HRV | RMSSD of beat intervals over the whole sleep, dropping changes above 35 % of the interval, minus an offset | 5.5 ms |
| Respiratory rate, skin temperature | From beat intervals and the temperature sensor during sleep | 0.2 breaths/min, 0.1 °C |
| Recovery | Logistic model on how unusual HRV and resting HR are against the last 21 nights, plus sleep performance, fitted on the export | 5.4 points on 270 held-out WHOOP nights; 8.1 points on 21 nights computed from band data |
| Sleep need and performance | Baseline plus sleep debt plus a strain term minus naps (formulas from wearable5.0) | not separately checked |
| Heart-rate zones | 40/60/70/80/90 % of heart-rate reserve; maximum HR is the 98th percentile of the export's daily maxima | usually within a minute or two per zone on matched workouts |
| Strain | Zone minutes weighted into a load, then a saturating curve, fitted on the export's workouts | 1.0 on 150 held-out workouts; 1.5 on whole days. Cardio load only: weightlifting reads about 2.5 low |
| Activities | Stretches of raised heart rate, or of walking with a moderately raised heart rate, outside sleep (settings in `metrics.ACT`) | Found 33 of 34 WHOOP-logged workouts; also logs light walks WHOOP skipped; durations run about 20 % long |
| Health warnings | A reading at least 2.5 standard deviations and a minimum amount past the 30-day average, in the direction that matters (`notify.WATCH`) | fired on about 19 days in one year of history |

WHOOP detects and labels workouts in its app, not on the band, so activity detection here is this
project's own rule. Days from the export are shown as WHOOP reported them; days computed from band
data are marked "Local".

## Files

| File | Purpose |
|---|---|
| `scan.py` | Passive scan; lists nearby devices and flags the band |
| `live_hr.py` | Reads only the open standard services (device info, battery) |
| `session.py` | Pairs if needed, then hello, battery, history range and live heart rate; read-only |
| `sync.py` | History download with marker restore; `--plan`, `--keep`, `--back-hours N`, `--fill` |
| `store.py` | SQLite schema (`data/whoop.db`) |
| `import_export.py` | Loads the official WHOOP export from `export/data` as source `whoop` |
| `ingest.py` | Decodes downloaded frames into per-second `samples` and `events` |
| `metrics.py` | Model fitting, daily metrics, zone minutes, activity detection, `compare()` |
| `dashboard.py` | Builds `dashboard/index.html` |
| `run.py` | Runs import, fitting, ingest, metrics, activities and dashboard in order |
| `notify.py` | The Telegram messages: morning (with warnings and the Sunday section) and evening |
| `healthspan.py` | Approximate "effective age" from WHOOP's published Healthspan method; one line in the Sunday section |
| `morning.py`, `evening.py`, `morning_loop.sh` | The two daily jobs and the loop that keeps them running |
| `backfill_retry.sh` | Example retry loop for a long history re-read |
| `tests/synthetic.py` | End-to-end check on made-up band data in a throwaway folder (needs your export in `export/data`) |
| `vendor/wearable5.0` | Protocol library (git submodule): framing, decoders, metric formulas, protocol notes |

Raw frames are kept untouched in `data/history/*.jsonl`; the database can always be rebuilt from
them. `data/`, `export/`, `dashboard/` and `.env` are not committed.

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| "Bluetooth device is turned off" | The terminal app lacks Bluetooth permission; grant it and restart the terminal |
| "band not found" | The phone is holding the band (force-close the WHOOP app or turn its Bluetooth off), the band is out of range, or its battery is flat |
| "Authentication is insufficient" / "not paired with this Mac" | The band was not in pairing mode (flashing blue), or the macOS pairing request was not approved within 30 seconds |
| "Peer removed pairing information" | The phone had the band in between, so the Mac's saved keys are stale: forget the band in System Settings, Bluetooth, then pair again |
| A download stops partway | The link dropped; run `sync.py` again. The marker is restored at the end of any completed run |
| "nothing served yet; waiting" during `--back-hours` | Normal on firmware 50.44.1.0: a far-back seek serves nothing in its first transfer, so the script waits and opens a second |
| To see what macOS is doing | `/usr/bin/log show --last 5m --predicate 'process == "bluetoothd"'` and look for `Stack.SMP` and `Server.LE.Security` lines |

## Known gaps

- Two of 21 calibration nights read more than two hours short on sleep; not yet investigated.
- The corrected-morning-summary path is new and lightly exercised.
- Behaviour after a membership ends (whether the band keeps recording, syncing with `--keep` only)
  is untested.
- macOS only; the scripts assume `bleak` on CoreBluetooth.
