"""Optional: read room temperature/humidity from an ecowitt-exporter /metrics page.

Only used to show the room sensor next to the AC reading in the API and web page;
these values are not re-exported (VictoriaMetrics already scrapes ecowitt-exporter).
"""

from __future__ import annotations

import logging
import threading
import time

import requests
from prometheus_client.parser import text_string_to_metric_families

log = logging.getLogger(__name__)


def parse(text: str) -> dict[str, dict[str, float]]:
    """{sensor: {"temperature": °C, "humidity": %}} from ecowitt_temp / ecowitt_humidity."""
    out: dict[str, dict[str, float]] = {}
    for fam in text_string_to_metric_families(text):
        if fam.name not in ("ecowitt_temp", "ecowitt_humidity"):
            continue
        for s in fam.samples:
            sensor = s.labels.get("sensor")
            if not sensor:
                continue
            v = float(s.value)
            if fam.name == "ecowitt_temp":
                unit = s.labels.get("unit", "c").lower()
                if unit == "f":
                    v = (v - 32) * 5 / 9
                elif unit != "c":
                    continue
                out.setdefault(sensor, {})["temperature"] = round(v, 2)
            else:
                out.setdefault(sensor, {})["humidity"] = v
    return out


class RoomSensors:
    def __init__(self, url: str, interval: float = 60):
        self.url = url
        self.interval = interval
        self.values: dict[str, dict[str, float]] = {}
        self.updated: float | None = None
        self._stop = threading.Event()

    def get(self, sensor: str | None) -> dict | None:
        if not sensor or sensor not in self.values or self.updated is None:
            return None
        if time.time() - self.updated > 3 * self.interval + 30:
            return None
        return self.values[sensor] | {"updated": self.updated}

    def fetch(self) -> None:
        try:
            r = requests.get(self.url, timeout=5)
            r.raise_for_status()
            self.values = parse(r.text)
            self.updated = time.time()
        except Exception as e:
            log.warning("room sensors: %s", e)

    def _run(self) -> None:
        while not self._stop.is_set():
            self.fetch()
            self._stop.wait(self.interval)

    def start(self) -> None:
        threading.Thread(target=self._run, name="room-sensors", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()
