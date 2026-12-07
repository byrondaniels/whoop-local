"""Run the whole local pipeline: import the WHOOP export (if present), decode any new downloads,
recompute daily metrics and rebuild the dashboard.

  run.py           rebuild everything
  run.py --open    ...and open the dashboard in the browser
  run.py --publish ...and copy the dashboard to another machine with scp (WHOOP_PUBLISH_DEST in .env)
"""
import os
import subprocess
import sys

import dashboard
import import_export
import ingest
import metrics
import store

HERE = os.path.dirname(os.path.abspath(__file__))

if __name__ == "__main__":
    db = store.connect()
    export = os.path.join(HERE, "export", "data")
    if os.path.exists(os.path.join(export, "physiological_cycles.csv")):
        print("export:", import_export.import_folder(db, export))
    print("recovery model:", metrics.fit_recovery(db))
    print("strain model:", metrics.fit_strain(db))
    for row in ingest.ingest_all(db):
        print("ingested:", row)
    print("local days:", metrics.compute_days(db))
    print("activities detected:", len(metrics.detect_activities(db)))
    both = metrics.compare(db)
    if both:
        print(f"{len(both)} days have both local and WHOOP values (see metrics.compare)")
    out = dashboard.build(db)
    print("dashboard:", out)
    if "--publish" in sys.argv:
        # Where to copy the dashboard: WHOOP_PUBLISH_DEST (an scp destination) and optional
        # WHOOP_PUBLISH_SSH_OPTS (extra ssh options, space separated), from .env or the environment.
        cfg = dict(os.environ)
        env = os.path.join(HERE, ".env")
        if os.path.exists(env):
            for line in open(env):
                if "=" in line and not line.lstrip().startswith("#"):
                    k, v = line.strip().split("=", 1)
                    cfg.setdefault(k.strip(), v.strip().strip('"').strip("'"))
        dest = cfg.get("WHOOP_PUBLISH_DEST")
        if not dest:
            print("PUBLISH SKIPPED: set WHOOP_PUBLISH_DEST in .env")
        else:
            opts = ["-o", "ConnectTimeout=8", "-o", "BatchMode=yes"] + cfg.get("WHOOP_PUBLISH_SSH_OPTS", "").split()
            r = subprocess.run(["scp", "-q"] + opts + [out, dest])
            print("published to the server" if r.returncode == 0 else "PUBLISH FAILED (server unreachable?)")
    if "--open" in sys.argv:
        subprocess.run(["open", out])
