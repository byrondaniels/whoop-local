"""Passive BLE scan: list nearby devices and flag anything that looks like a WHOOP band.

Does not connect to anything.
"""
import asyncio
import sys

from bleak import BleakScanner

WHOOP_SERVICE_PREFIXES = ("fd4b0001", "61080001")  # 5.0/MG, 4.0
HEART_RATE_SERVICE = "0000180d"


async def main(seconds: float) -> None:
    found = await BleakScanner.discover(timeout=seconds, return_adv=True)
    rows = []
    for address, (device, adv) in found.items():
        name = adv.local_name or device.name or ""
        uuids = [u.lower() for u in adv.service_uuids]
        is_whoop = "whoop" in name.lower() or any(
            u.startswith(WHOOP_SERVICE_PREFIXES) for u in uuids
        )
        rows.append((is_whoop, adv.rssi, name, address, uuids, adv.manufacturer_data))
    rows.sort(key=lambda r: (not r[0], -r[1]))
    print(f"{len(rows)} devices seen in {seconds:.0f}s")
    for is_whoop, rssi, name, address, uuids, mfr in rows:
        if not is_whoop and not name:
            continue
        tag = "WHOOP >>" if is_whoop else "        "
        hr = " [heart-rate service]" if any(u.startswith(HEART_RATE_SERVICE) for u in uuids) else ""
        print(f"{tag} {rssi:4d} dBm  {name or '(no name)':28s} {address}{hr}")
        if is_whoop:
            print(f"           services: {uuids}")
            print(f"           manufacturer data: { {k: v.hex() for k, v in mfr.items()} }")
    if not any(r[0] for r in rows):
        print("No WHOOP band seen.")


if __name__ == "__main__":
    asyncio.run(main(float(sys.argv[1]) if len(sys.argv) > 1 else 15))
