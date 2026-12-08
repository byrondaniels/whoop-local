#!/bin/zsh
# Runs the two daily Telegram jobs: the morning summary and the 20:00 zones-and-steps summary.
# Start: nohup ./morning_loop.sh >> data/morning.log 2>&1 &
cd "$(dirname "$0")"
hour() { echo $((10#$(date +%H))); }
while true; do
  if [ $(hour) -lt 13 ]; then
    .venv/bin/python -u morning.py "$@"          # returns once the morning is dealt with (13:00 at the latest)
    while [ $(hour) -lt 13 ]; do sleep 300; done
  fi
  while [ $(hour) -lt 20 ]; do sleep 120; done
  [ $(hour) -lt 23 ] && .venv/bin/python -u evening.py "$@"
  while [ $(hour) -ge 13 ]; do sleep 300; done   # wait for midnight, then arm the morning job
done
