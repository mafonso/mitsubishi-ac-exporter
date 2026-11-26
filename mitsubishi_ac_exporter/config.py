"""Configuration: a YAML file (units, intervals) plus a few environment variables."""

from __future__ import annotations

import dataclasses
import os
import re

import yaml

_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")


@dataclasses.dataclass(frozen=True)
class UnitConfig:
    id: str  # stable id used in URLs and the `unit` metric label
    name: str  # human-readable room name (`room` label)
    host: str  # adapter IP or hostname
    sensor: str = ""  # matching room sensor channel (e.g. Ecowitt "ch1"), `sensor` label
    outdoor: str = ""  # outdoor unit this indoor unit is on (multi-split grouping), `outdoor` label
    model: str = ""  # indoor unit model, informational


@dataclasses.dataclass(frozen=True)
class Config:
    units: tuple[UnitConfig, ...]
    poll_interval: float = 30.0
    unit_info_interval: float = 300.0
    listen_host: str = "0.0.0.0"
    port: int = 8089
    control_token: str = ""  # empty: control API disabled
    room_sensors_url: str = ""  # optional ecowitt-exporter /metrics URL
    room_sensors_interval: float = 60.0

    @property
    def control_enabled(self) -> bool:
        return bool(self.control_token)


def parse(data: dict, env: dict[str, str] | None = None) -> Config:
    env = os.environ if env is None else env
    data = data or {}
    raw_units = data.get("units") or []
    if not raw_units:
        raise ValueError("config: 'units' is empty")
    units = []
    seen = set()
    for i, u in enumerate(raw_units):
        try:
            uid = str(u["id"])
            host = str(u["host"])
        except (KeyError, TypeError) as e:
            raise ValueError(f"config: units[{i}] needs 'id' and 'host'") from e
        if not _ID_RE.match(uid):
            raise ValueError(f"config: units[{i}].id {uid!r} must match {_ID_RE.pattern}")
        if uid in seen:
            raise ValueError(f"config: duplicate unit id {uid!r}")
        seen.add(uid)
        units.append(
            UnitConfig(
                id=uid,
                name=str(u.get("name") or uid),
                host=host,
                sensor=str(u.get("sensor") or ""),
                outdoor=str(u.get("outdoor") or ""),
                model=str(u.get("model") or ""),
            )
        )

    room = data.get("room_sensors") or {}
    return Config(
        units=tuple(units),
        poll_interval=float(data.get("poll_interval", 30)),
        unit_info_interval=float(data.get("unit_info_interval", 300)),
        listen_host=str(data.get("listen_host", "0.0.0.0")),
        port=int(env.get("PORT") or data.get("port", 8089)),
        control_token=env.get("CONTROL_TOKEN", "").strip(),
        room_sensors_url=str(env.get("ROOM_SENSORS_URL") or room.get("url") or ""),
        room_sensors_interval=float(room.get("interval", 60)),
    )


def load(path: str) -> Config:
    with open(path, encoding="utf-8") as f:
        return parse(yaml.safe_load(f))
