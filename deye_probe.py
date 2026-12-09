"""Manual Deye Cloud probe. Reads DEYE_* from .env, only reads data.

    python deye_probe.py token              # check login (the token is not printed)
    python deye_probe.py devices            # stations and devices on the account
    python deye_probe.py latest [SN]        # device/latest as key = value unit
    python deye_probe.py station [ID]       # station/latest
    python deye_probe.py points [SN]        # measure points the device supports
    python deye_probe.py alerts [SN]        # device alerts for the last 7 days
    python deye_probe.py today [SN]         # daily totals for today

Raw responses go to deye_raw/<command>.json (gitignored). Use the
``latest`` output to check deye_dashboard.KEYS.
"""

import json
import os
import sys
import time
from pathlib import Path

import deye_schemas as schemas
from deye_client import DeyeClient
from ecoflow_client import load_env

RAW_DIR = Path("deye_raw")


def dump(name, model):
    RAW_DIR.mkdir(exist_ok=True)
    data = model.model_dump(mode="json")
    data.pop("accessToken", None)
    data.pop("refreshToken", None)
    path = RAW_DIR / f"{name}.json"
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"→ {path}")


def main():
    load_env()
    if len(sys.argv) < 2:
        print(__doc__)
        return 1
    command = sys.argv[1]
    arg = sys.argv[2] if len(sys.argv) > 2 else None
    client = DeyeClient.from_env()
    sn = arg or os.environ.get("DEYE_SN", "").strip()

    if command == "token":
        client.token()
        print("Токен отримано.")
    elif command == "devices":
        for station, device in client.list_devices():
            print(f"станція {station.id} «{station.name}» · {device.deviceType} · SN {device.deviceSn} · стан {device.deviceState}")
    elif command == "latest":
        response = client.device_latest([sn])
        dump("latest", response)
        for item in response.deviceDataList:
            print(f"SN {item.deviceSn} · стан {item.deviceState} · час {item.collectionTime}")
            for point in item.dataList:
                print(f"  {point.key} = {point.value} {point.unit or ''}")
    elif command == "station":
        station_id = int(arg) if arg else client.find_station_id(os.environ.get("DEYE_SN", "").strip())
        response = client.station_latest(station_id)
        dump("station", response)
        print(json.dumps(response.model_dump(mode="json"), ensure_ascii=False, indent=2))
    elif command == "points":
        response = client._call(schemas.Envelope, "/v1.0/device/measurePoints", {"deviceSn": sn})
        dump("points", response)
        print(json.dumps(response.model_dump(mode="json"), ensure_ascii=False, indent=2))
    elif command == "alerts":
        now = time.time()
        response = client.device_alerts(sn, now - 7 * 24 * 3600, now)
        dump("alerts", response)
        for alert in response.alertList:
            print(f"{alert.alertCode} {alert.alertName} · статус {alert.status} · {alert.alertStartTime}")
    elif command == "today":
        response = client.device_history_day(sn)
        dump("today", response)
        for row in response.dataList:
            for item in row.itemList:
                print(f"{item.name or item.key}: {item.value} {item.unit or ''}")
    else:
        print(__doc__)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
