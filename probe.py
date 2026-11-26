#!/usr/bin/env python3
"""Read-only probe: poll Mitsubishi MAC-577IF-E adapters and print a flat JSON per unit.

Usage: probe.py 192.0.2.10 192.0.2.11 ...
Never sends a command: only the status request, without the CONNECT element,
so the MELCloud setting on the adapter is left untouched.
"""

import enum
import json
import sys
import time

from pymitsubishi import MitsubishiController


def flat(obj, prefix=""):
    out = {}
    if obj is None:
        return out
    for k, v in vars(obj).items():
        if k.startswith("_"):
            continue
        if isinstance(v, enum.Enum):
            v = v.name
        out[prefix + k] = v
    return out


def probe(host: str) -> dict:
    t0 = time.monotonic()
    ctrl = MitsubishiController.create(host)
    ctrl.fetch_status()
    elapsed = time.monotonic() - t0
    s = ctrl.state
    row = {"host": host, "poll_seconds": round(elapsed, 2), "mac": s.mac, "serial": s.serial, "rssi": s.rssi}
    row |= flat(s.general, "general.")
    row |= flat(s.sensors, "sensors.")
    row |= flat(s.energy, "energy.")
    row |= flat(s.errors, "errors.")
    row |= flat(s.auto_state, "auto.")
    ctrl.api.close()
    return row


if __name__ == "__main__":
    for h in sys.argv[1:]:
        try:
            print(json.dumps(probe(h), default=str))
        except Exception as e:  # keep going on a flaky unit
            print(json.dumps({"host": h, "error": repr(e)}))
