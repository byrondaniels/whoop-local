#!/bin/zsh
# Keeps the daily morning job running. Start: nohup ./morning_loop.sh >> data/morning.log 2>&1 &
cd "$(dirname "$0")"
hour() { echo $((10#$(date +%H))); }
while true; do
  .venv/bin/python -u morning.py "$@"            # returns once the morning is dealt with (13:00 at the latest)
  while [ $(hour) -lt 13 ]; do sleep 300; done   # do not re-arm for the same morning
  sleep 60
done
