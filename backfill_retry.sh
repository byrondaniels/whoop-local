#!/bin/zsh
# Keep trying to finish the history re-read and restore the band's sync marker.
# Stops on success, or at 04:30 so it cannot collide with the morning job.
cd "$(dirname "$0")"
while [ -f data/history/marker.json ]; do
  h=$(date +%H%M)
  if [ "$h" -ge 0430 ] && [ "$h" -lt 1300 ]; then echo "stopping for the morning job $(date)" >> data/history/backfill2.log; exit 1; fi
  .venv/bin/python -u sync.py --back-hours 600 --fill >> data/history/backfill2.log 2>&1
  echo "retry exit $? $(date +%H:%M:%S)" >> data/history/backfill2.log
  [ -f data/history/marker.json ] && sleep 60
done
.venv/bin/python -c "import notify; notify.send('Band history download finished and the sync marker is restored. Safe to re-pair the phone if you want.')"
