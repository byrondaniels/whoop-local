"""Download the history stored on the WHOOP 5.0 band to this Mac.

Default (membership still active): download everything since the last sync, then put the
band's "already synced" marker (trim) back where it was, so the official WHOOP app still
receives the same data on its next sync.

  sync.py            download, then restore the marker
  sync.py --keep     download and leave the marker advanced (use once the membership is gone)
  sync.py --plan     connect and report how much is waiting; download nothing
  sync.py --back-hours N   also re-read about N hours that were already synced (the band keeps
                           roughly three weeks), then restore the marker as usual

The original marker is written to data/history/marker.json before anything moves and removed once
it is restored. If a run dies, the next run finishes the download and restores to that saved marker.

Every frame is written and flushed to disk before its chunk is acknowledged.
Never sends a command the protocol schema marks destructive.
"""
import argparse
import asyncio
import datetime as dt
import json
import os
import struct
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "vendor", "wearable5.0", "python"))

from bleak import BleakClient, BleakScanner  # noqa: E402
from whoop5.decode import decode_frame  # noqa: E402
from whoop5.framing import Reassembler, build_command  # noqa: E402

TO_STRAP = "fd4b0002-cce1-4033-93ce-002d5875f58a"
NOTIFY = [f"fd4b000{n}-cce1-4033-93ce-002d5875f58a" for n in (3, 4, 5)]
ABORT_HISTORY, SEND_HISTORY, HISTORY_RESULT, GET_DATA_RANGE, GET_HELLO = 20, 22, 23, 34, 145
ALLOWED = {ABORT_HISTORY, SEND_HISTORY, HISTORY_RESULT, GET_DATA_RANGE, GET_HELLO}
PAGES_PER_HOUR = 245
OUT = os.path.join(HERE, "data", "history")
BATTERY_LOG = os.path.join(HERE, "data", "battery.jsonl")


def stamp(t):
    return dt.datetime.fromtimestamp(t).strftime("%m-%d %H:%M:%S")


class Band:
    def __init__(self, client, path):
        self.c, self.seq = client, 0
        self.log = open(path, "a")
        self.streams = {u: Reassembler() for u in NOTIFY}
        self.replies, self.record_times, self.ends, self.complete = [], [], [], False
        self.end_token = None
        self.chunk_times, self.last_chunk_max = [], 0

    def on_notify(self, uuid, data):
        for f in self.streams[uuid].feed(bytes(data)):
            self.log.write(json.dumps({"hex": f.hex(), "t": time.time()}) + "\n")
            try:
                d = decode_frame(f)
            except Exception:  # noqa: BLE001  (kept raw on disk regardless)
                continue
            if d.get("packet_type") == 36:
                self.replies.append(d)
                if d.get("command") == GET_HELLO and (d.get("fields") or {}).get("battery_tenths") is not None:
                    with open(BATTERY_LOG, "a") as b:  # one reading per sync, for the morning message
                        b.write(json.dumps({"t": time.time(), "pct": d["fields"]["battery_tenths"] / 10}) + "\n")
            elif d.get("packet_type") == 49:
                if d.get("meta_type") == 2:
                    self.log.flush()
                    os.fsync(self.log.fileno())
                    self.end_token = f[21:29]
                    self.ends.append(d.get("unix_s"))
                    self.last_chunk_max = max(self.chunk_times) if self.chunk_times else self.last_chunk_max
                    self.chunk_times = []
                elif d.get("meta_type") == 3:
                    self.complete = True
            elif d.get("layout") is not None and d.get("unix_s"):
                self.record_times.append(d["unix_s"])
                self.chunk_times.append(d["unix_s"])

    async def send(self, command, args=b""):
        assert command in ALLOWED
        self.seq = (self.seq + 1) & 0xFF
        await self.c.write_gatt_char(TO_STRAP, build_command(command, args, sequence=self.seq), response=True)

    async def data_range(self):
        self.replies.clear()
        await self.send(GET_DATA_RANGE, b"\x00")
        end = time.time() + 4
        while time.time() < end:
            for d in self.replies:
                if d.get("command") == GET_DATA_RANGE and d.get("fields"):
                    return d["fields"]
            await asyncio.sleep(0.05)
        return None


def trim_position(r):
    """(page, wrap) of trim; a trim page above the write head is from the previous ring pass."""
    wrap = r["write_wrap"]
    return r["trim_page"], (wrap if r["trim_page"] <= r["write_page"] else wrap - 1)


async def wait_first_end(band, seconds=15):
    end = time.time() + seconds
    while time.time() < end and not band.ends:
        await asyncio.sleep(0.05)
    return bool(band.ends)


async def restore_trim(band, page, wrap):
    """Put trim back. An acknowledgement naming an older page only moves trim during a transfer."""
    for attempt in (1, 2):
        await band.send(HISTORY_RESULT, b"\x01" + struct.pack("<II", page, wrap))
        await asyncio.sleep(1)
        await band.send(ABORT_HISTORY, b"\x00")
        await asyncio.sleep(1)
        r = await band.data_range()
        if r and r["trim_page"] == page:
            return True
        if attempt == 1:
            print("  marker not back yet; opening a second transfer to move it", flush=True)
            band.ends.clear()
            await band.send(SEND_HISTORY, b"\x00")
            if not await wait_first_end(band):
                break
    return False


async def main(args) -> int:
    os.makedirs(OUT, exist_ok=True)
    path = os.path.join(OUT, dt.datetime.now().strftime("frames-%Y%m%d-%H%M%S.jsonl"))
    print("scanning ...", flush=True)
    dev = await BleakScanner.find_device_by_filter(
        lambda d, a: "whoop" in (a.local_name or d.name or "").lower(), timeout=20)
    if dev is None:
        print("band not found: it is probably connected to the phone")
        return 2
    async with BleakClient(dev, timeout=30) as client:
        band = Band(client, path)
        try:
            await band.send(GET_HELLO, b"\x01")
        except Exception as e:  # noqa: BLE001
            print(f"not paired with this Mac ({str(e)[-45:]}); run session.py with the band in pairing mode first")
            return 3
        for u in NOTIFY:
            await client.start_notify(u, lambda ch, d, u=u: band.on_notify(u, d))
        await asyncio.sleep(1)
        before = await band.data_range()
        if not before:
            print("no reply to the history range request")
            return 4
        page, wrap = trim_position(before)
        behind, newest = before["pages_behind"], before["newest_unix"]
        print(f"waiting on the band: {behind} pages, about {behind / PAGES_PER_HOUR:.1f} h, "
              f"from {stamp(before['trim_clock_s'])} to {stamp(newest)}", flush=True)
        print(f"marker (trim) is at page {page}, wrap {wrap}", flush=True)
        marker_file = os.path.join(OUT, "marker.json")
        if os.path.exists(marker_file):
            saved = json.load(open(marker_file))
            page, wrap = saved["page"], saved["wrap"]
            print(f"unfinished earlier run: will restore the marker to page {page}, wrap {wrap} at the end", flush=True)
        with open(os.path.join(OUT, "sync_log.jsonl"), "a") as f:
            f.write(json.dumps({"t": time.time(), "file": path, "before": before, "keep": args.keep,
                                "plan": args.plan, "back_hours": args.back_hours}) + "\n")
        if args.plan:
            return 0

        seeking = False
        if args.fill and args.back_hours:
            import sqlite3
            have = sqlite3.connect(os.path.join(HERE, "data", "whoop.db")).execute("SELECT MIN(unix_s) FROM samples").fetchone()[0]
            if have:
                newest = have
                print(f"will stop at {stamp(have)}, where the data already on this Mac begins", flush=True)
        if args.back_hours and not os.path.exists(marker_file):
            total = before["total_pages"]
            back = min(int(args.back_hours * PAGES_PER_HOUR), total - 3000)  # stay clear of pages about to be overwritten
            target = before["write_page"] - back
            t_page, t_wrap = (target, before["write_wrap"]) if target >= 0 else (target + total, before["write_wrap"] - 1)
            if back <= behind:
                print("that span is already waiting; nothing to move", flush=True)
            else:
                json.dump({"page": page, "wrap": wrap, "t": time.time()}, open(marker_file, "w"))
                print(f"moving the marker back {back} pages to page {t_page}, wrap {t_wrap}", flush=True)
                await band.send(SEND_HISTORY, b"\x00")
                if not await wait_first_end(band):
                    print("no first chunk; marker not moved")
                    os.remove(marker_file)
                    return 5
                # The band serves from the old page straight away, in this same transfer.
                await band.send(HISTORY_RESULT, b"\x01" + struct.pack("<II", t_page, t_wrap))
                band.ends.clear()
                band.record_times.clear()
                band.chunk_times.clear()
                band.last_chunk_max, band.complete = 0, False
                seeking = True
        elif not args.keep and behind:
            json.dump({"page": page, "wrap": wrap, "t": time.time()}, open(marker_file, "w"))
        if not behind and not seeking:
            return 0

        if not seeking:
            await band.send(SEND_HISTORY, b"\x00")
        seek_tries = 0
        started = not seeking  # after a seek, only acknowledge once old data is arriving
        acked, last, t0, reached, shown = 0, time.time(), time.time(), False, 0
        while time.time() - last < 25 and not band.complete:
            if len(band.ends) > acked:
                acked, last = len(band.ends), time.time()
                if not started and band.end_token == b"\xff" * 8 and seek_tries < 4:
                    # Far-back seek on firmware 50.44: the marker has moved but this transfer serves
                    # nothing. Let the band finish repeating its empty end marker, then open a new
                    # transfer without a new seek; that one serves the data.
                    seek_tries += 1
                    print(f"  nothing served yet; waiting, then opening transfer {seek_tries + 1}", flush=True)
                    await asyncio.sleep(25)
                    await band.send(ABORT_HISTORY, b"\x00")
                    await asyncio.sleep(2)
                    where = await band.data_range()
                    print(f"  marker now at page {where and where['trim_page']}", flush=True)
                    band.ends.clear()
                    band.chunk_times.clear()
                    acked, band.last_chunk_max, last = 0, 0, time.time()
                    await band.send(SEND_HISTORY, b"\x00")
                    continue
                started = started or 0 < band.last_chunk_max < before["trim_clock_s"]
                reached = started and band.last_chunk_max >= newest
                if time.time() - shown > 60 and band.last_chunk_max:
                    shown = time.time()
                    print(f"  chunk {acked}, up to {stamp(band.last_chunk_max)}, {len(band.record_times)} records", flush=True)
                if reached and not args.keep:
                    break  # leave the last chunk unacknowledged so the transfer is still open for the restore
                if started:
                    await band.send(HISTORY_RESULT, b"\x01" + band.end_token)
            await asyncio.sleep(0.02)
        times = band.record_times
        print(f"downloaded {len(times)} records in {acked} chunks, {time.time() - t0:.0f}s"
              + (f", {stamp(min(times))} .. {stamp(max(times))}" if times else ""), flush=True)
        stalled = not (reached or band.complete)
        if stalled:
            print("WARNING: the transfer stalled before reaching the newest data", flush=True)

        if args.keep:
            await asyncio.sleep(1)
        else:
            ok = await restore_trim(band, page, wrap)
            if ok and os.path.exists(marker_file):
                os.remove(marker_file)
            print("marker restored: the WHOOP app will receive this data too" if ok else
                  f"WARNING: marker NOT restored (wanted page {page}); do not open the WHOOP app yet", flush=True)
        after = await band.data_range()
        if after:
            print(f"now waiting on the band: {after['pages_behind']} pages from {stamp(after['trim_clock_s'])}", flush=True)
        with open(os.path.join(OUT, "sync_log.jsonl"), "a") as f:
            f.write(json.dumps({"t": time.time(), "file": path, "after": after, "records": len(times)}) + "\n")
    print("saved", path)
    return 6 if stalled else 0  # the marker is restored either way; the caller should just try again


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--keep", action="store_true", help="leave the marker advanced (no WHOOP app to feed)")
    p.add_argument("--back-hours", type=float, default=0, help="also re-read about this many already-synced hours")
    p.add_argument("--fill", action="store_true",
                   help="with --back-hours: stop once the re-read reaches data already in the database")
    p.add_argument("--plan", action="store_true", help="report what is waiting; download nothing")
    sys.exit(asyncio.run(main(p.parse_args())))
