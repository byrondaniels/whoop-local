"""First proprietary session with the WHOOP 5.0 band: hello, battery, stored-history range,
then live heart rate for a short while.

Read-only: sends no history download, no history acknowledgement, and none of the commands
the protocol schema marks destructive. Needs the band bonded to this Mac (band in pairing
mode, flashing blue), which takes the bond away from the phone.
"""
import asyncio
import json
import os
import struct
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor", "wearable5.0", "python"))

from bleak import BleakClient, BleakScanner  # noqa: E402
from whoop5.decode import decode_frame, schema  # noqa: E402
from whoop5.framing import Reassembler, build_command  # noqa: E402

SERVICE = "fd4b0001-cce1-4033-93ce-002d5875f58a"
TO_STRAP = "fd4b0002-cce1-4033-93ce-002d5875f58a"
NOTIFY = [f"fd4b000{n}-cce1-4033-93ce-002d5875f58a" for n in (3, 4, 5)]
TOGGLE_REALTIME_HR, GET_BATTERY_LEVEL, GET_DATA_RANGE, GET_HELLO, GET_CLOCK = 3, 26, 34, 145, 147
ALLOWED = {TOGGLE_REALTIME_HR, GET_BATTERY_LEVEL, GET_DATA_RANGE, GET_HELLO, GET_CLOCK}
assert not ALLOWED & set(schema()["commands"]["destructive"])

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")


async def main(seconds: float) -> int:
    os.makedirs(OUT, exist_ok=True)
    log = open(os.path.join(OUT, "frames.jsonl"), "a")
    print("scanning ...", flush=True)
    dev = await BleakScanner.find_device_by_filter(
        lambda d, a: "whoop" in (a.local_name or d.name or "").lower(), timeout=20)
    if dev is None:
        print("band not found: it is probably still connected to the phone")
        return 2
    print("found", dev.name, flush=True)
    streams = {u: Reassembler() for u in NOTIFY}
    hr_samples = []
    seq = 0

    def on_notify(uuid, data):
        for f in streams[uuid].feed(bytes(data)):
            log.write(json.dumps({"hex": f.hex(), "t": time.time(), "ch": uuid[4:8]}) + "\n")
            log.flush()
            try:
                d = decode_frame(f)
            except Exception as e:  # noqa: BLE001
                d = {"decode_error": str(e)}
            if f[8] == 40:
                hr_samples.append(d)
                print("HR", {k: v for k, v in d.items() if k in ("heart_rate", "rr_ms", "rr", "unix_s")}, flush=True)
            else:
                short = {k: v for k, v in d.items() if k != "hex" and not isinstance(v, (bytes, bytearray))}
                print(f"[{uuid[4:8]}] type {f[8]} cmd {f[10]} len {len(f)}: {str(short)[:300]}", flush=True)

    async def send(client, command, args=b""):
        nonlocal seq
        assert command in ALLOWED
        seq = (seq + 1) & 0xFF
        await client.write_gatt_char(TO_STRAP, build_command(command, args, sequence=seq), response=True)

    class NotPaired(Exception):
        pass

    async def run(client):
        # macOS starts pairing on the first refused request. Try a harmless hello write a
        # few times; if the link stays unencrypted, the caller reconnects and tries again.
        for attempt in range(4):
            try:
                await send(client, GET_HELLO, b"\x01")
                print("  link is encrypted", flush=True)
                break
            except Exception as e:  # noqa: BLE001
                print(f"  not paired yet: {str(e)[-40:]}", flush=True)
                if attempt == 3:
                    raise NotPaired()
                await asyncio.sleep(2)
        for u in NOTIFY:
            await client.start_notify(u, lambda ch, d, u=u: on_notify(u, d))
        print("subscribed; sending hello", flush=True)
        await send(client, GET_HELLO, b"\x01")
        await asyncio.sleep(1.5)
        await send(client, GET_BATTERY_LEVEL, b"\x00")
        await asyncio.sleep(1)
        await send(client, GET_CLOCK, b"\x00")
        await asyncio.sleep(1)
        await send(client, GET_DATA_RANGE, b"\x00")
        await asyncio.sleep(1.5)
        print(f"live heart rate on for {seconds:.0f}s", flush=True)
        await send(client, TOGGLE_REALTIME_HR, b"\x01")
        await asyncio.sleep(seconds)
        await send(client, TOGGLE_REALTIME_HR, b"\x00")
        await asyncio.sleep(1)
    deadline = time.time() + 180
    while True:
        try:
            async with BleakClient(dev, timeout=30) as client:
                print("connected", flush=True)
                await run(client)
            break
        except NotPaired:
            if time.time() > deadline:
                print("gave up: the band never accepted pairing")
                return 3
            print("  reconnecting ...", flush=True)
            await asyncio.sleep(1)
    print(f"done: {len(hr_samples)} live heart-rate packets; frames saved in {OUT}/frames.jsonl")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main(float(sys.argv[1]) if len(sys.argv) > 1 else 30)))
