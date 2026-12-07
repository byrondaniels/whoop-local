"""Connect to the WHOOP band and read only standard, open Bluetooth data:
the service list, device information, battery level and live heart rate.

Sends nothing to the proprietary WHOOP service and does not touch history.
"""
import asyncio
import sys

from bleak import BleakClient, BleakScanner

HR_MEASUREMENT = "00002a37-0000-1000-8000-00805f9b34fb"
BATTERY_LEVEL = "00002a19-0000-1000-8000-00805f9b34fb"
DEVICE_INFO_SERVICE = "0000180a-0000-1000-8000-00805f9b34fb"


def parse_hr(data: bytearray):
    flags = data[0]
    i = 1
    if flags & 0x01:
        bpm = int.from_bytes(data[i:i + 2], "little"); i += 2
    else:
        bpm = data[i]; i += 1
    if flags & 0x08:
        i += 2  # energy expended
    rr = []
    if flags & 0x10:
        while i + 1 < len(data):
            rr.append(int.from_bytes(data[i:i + 2], "little")); i += 2
    return bpm, rr, flags


async def main(seconds: float) -> None:
    device = await BleakScanner.find_device_by_filter(
        lambda d, adv: "whoop" in (adv.local_name or d.name or "").lower(), timeout=20
    )
    if device is None:
        print("No WHOOP band found advertising.")
        return
    print(f"Connecting to {device.name} ...")
    async with BleakClient(device, timeout=30) as client:
        print("Connected. Services:")
        for service in client.services:
            print(f"  {service.uuid}  {service.description}")
            for ch in service.characteristics:
                print(f"      {ch.uuid}  {','.join(ch.properties)}")
        for service in client.services:
            if service.uuid == DEVICE_INFO_SERVICE:
                for ch in service.characteristics:
                    if "read" in ch.properties:
                        try:
                            value = await client.read_gatt_char(ch)
                            print(f"Device info {ch.description}: {bytes(value)!r}")
                        except Exception as e:  # noqa: BLE001
                            print(f"Device info {ch.description}: read failed ({e})")
        try:
            level = await client.read_gatt_char(BATTERY_LEVEL)
            print(f"Battery: {level[0]}%")
        except Exception as e:  # noqa: BLE001
            print(f"Battery read failed ({e})")

        count = 0

        def on_hr(_, data: bytearray):
            nonlocal count
            count += 1
            bpm, rr, flags = parse_hr(data)
            print(f"HR {bpm:3d} bpm  rr={rr}  flags=0x{flags:02x}  raw={bytes(data).hex()}")

        try:
            await client.start_notify(HR_MEASUREMENT, on_hr)
            await asyncio.sleep(seconds)
            await client.stop_notify(HR_MEASUREMENT)
            print(f"{count} heart-rate samples in {seconds:.0f}s")
        except Exception as e:  # noqa: BLE001
            print(f"Heart-rate subscribe failed ({e})")
    print("Disconnected.")


if __name__ == "__main__":
    asyncio.run(main(float(sys.argv[1]) if len(sys.argv) > 1 else 20))
