"""Translate between pymitsubishi objects and this service's plain names.

Every enum read from the device may come back as a raw int when the library does
not know the value (`try_enum_or_log` returns the int), so all readers accept both.
"""

from __future__ import annotations

import enum
from typing import Any

from pymitsubishi import (
    DriveMode,
    HorizontalWindDirection,
    PowerOnOff,
    VerticalWindDirection,
    WindSpeed,
)
from pymitsubishi.mitsubishi_parser import AutoMode, ParsedDeviceState, RemoteLock

# --- names used by the API, the web page and metric labels -------------------------

MODES = {
    "heat": DriveMode.HEATER,
    "cool": DriveMode.COOLER,
    "dry": DriveMode.DEHUM,
    "fan": DriveMode.FAN,
    "auto": DriveMode.AUTO,
}
# Reading back: AUTO is written as 8 and may be read as 0 or as the raw int 8.
_MODE_BY_VALUE = {m.value: name for name, m in MODES.items()} | {8: "auto"}

FAN_SPEEDS = {
    "auto": WindSpeed.AUTO,
    "1": WindSpeed.S1,
    "2": WindSpeed.S2,
    "3": WindSpeed.S3,
    "4": WindSpeed.S4,
    "5": WindSpeed.FULL,
}
VANES_VERTICAL = {
    "auto": VerticalWindDirection.AUTO,
    "1": VerticalWindDirection.V1,
    "2": VerticalWindDirection.V2,
    "3": VerticalWindDirection.V3,
    "4": VerticalWindDirection.V4,
    "5": VerticalWindDirection.V5,
    "swing": VerticalWindDirection.SWING,
}
VANES_HORIZONTAL = {m.name.lower(): m for m in HorizontalWindDirection}
AUTO_MODES = {m.name.lower(): m for m in AutoMode}

TEMPERATURE_MIN = 16.0
TEMPERATURE_MAX = 31.0

ERROR_CODE_NORMAL = 0x8000


def _value(v: Any) -> int | None:
    if isinstance(v, enum.Enum):
        return int(v.value)
    if isinstance(v, int):
        return v
    return None


def _name(table: dict[str, enum.Enum], v: Any) -> str:
    """Name of an enum value in `table`, or 'unknown_<n>' for values the library did not know."""
    n = _value(v)
    for name, member in table.items():
        if member.value == n:
            return name
    return f"unknown_{n}"


def mode_name(v: Any) -> str:
    n = _value(v)
    return _MODE_BY_VALUE.get(n, f"unknown_{n}")


def remote_locks(v: Any) -> dict[str, bool]:
    n = _value(v) or 0
    return {
        "power": bool(n & RemoteLock.PowerLocked),
        "mode": bool(n & RemoteLock.ModeLocked),
        "temperature": bool(n & RemoteLock.TemperatureLocked),
    }


def snapshot(state: ParsedDeviceState) -> dict[str, Any]:
    """Flatten a parsed device state into JSON-friendly values."""
    out: dict[str, Any] = {"serial": state.serial or None, "mac": state.mac or None}
    g = state.general
    if g is not None:
        out |= {
            "power": _value(g.power_on_off) == PowerOnOff.ON.value,
            "mode": mode_name(g.drive_mode),
            "target_temperature": g.temperature,
            "fan_speed": _name(FAN_SPEEDS, g.wind_speed),
            "vane_vertical": _name(VANES_VERTICAL, g.vertical_wind_direction),
            "vane_horizontal": _name(VANES_HORIZONTAL, g.horizontal_wind_direction),
            "power_saving": bool(g.is_power_saving),
            "remote_lock": remote_locks(g.remote_lock),
        }
    s = state.sensors
    if s is not None:
        out |= {
            "room_temperature": s.inside_temperature_1_fine
            if s.inside_temperature_1_fine is not None
            else s.inside_temperature_1_coarse,
            "room_temperature_2": s.inside_temperature_2,
            "outside_temperature": s.outside_temperature,
            "runtime_minutes": s.runtime_minutes,
        }
    e = state.energy
    if e is not None:
        out |= {
            "operating": bool(e.operating),
            "power_watts": e.power_watt,
            # 16-bit counter of 100 Wh: wraps at 6553.5 kWh.
            "energy_kwh": e.energy_hecto_watt_hour / 10,
        }
    if state.errors is not None:
        out |= {
            "error_code": state.errors.error_code,
            "abnormal": state.errors.error_code != ERROR_CODE_NORMAL,
        }
    if state.auto_state is not None:
        out["auto_mode"] = _name(AUTO_MODES, state.auto_state.auto_mode)
    return out


# --- control requests ------------------------------------------------------------

CONTROL_FIELDS = (
    "power",
    "mode",
    "target_temperature",
    "fan_speed",
    "vane_vertical",
    "vane_horizontal",
    "power_saving",
)


class InvalidRequest(ValueError):
    pass


def _pick(table: dict[str, enum.Enum], field: str, v: Any) -> enum.Enum:
    key = str(v).lower()
    if key not in table:
        raise InvalidRequest(f"{field}: must be one of {', '.join(table)}")
    return table[key]


def _bool(field: str, v: Any) -> bool:
    if isinstance(v, bool):
        return v
    if isinstance(v, str) and v.lower() in ("on", "off", "true", "false"):
        return v.lower() in ("on", "true")
    raise InvalidRequest(f"{field}: must be true/false (or \"on\"/\"off\")")


def parse_control(body: Any) -> dict[str, Any]:
    """Validate a control request body. Returns {field: library value} in a fixed order."""
    if not isinstance(body, dict) or not body:
        raise InvalidRequest(f"body must be a JSON object with any of: {', '.join(CONTROL_FIELDS)}")
    unknown = set(body) - set(CONTROL_FIELDS)
    if unknown:
        raise InvalidRequest(f"unknown field(s): {', '.join(sorted(unknown))}")
    out: dict[str, Any] = {}
    for field in CONTROL_FIELDS:
        if field not in body:
            continue
        v = body[field]
        if field == "power":
            out[field] = PowerOnOff.ON if _bool(field, v) else PowerOnOff.OFF
        elif field == "power_saving":
            out[field] = _bool(field, v)
        elif field == "mode":
            out[field] = _pick(MODES, field, v)
        elif field == "fan_speed":
            out[field] = _pick(FAN_SPEEDS, field, v)
        elif field == "vane_vertical":
            out[field] = _pick(VANES_VERTICAL, field, v)
        elif field == "vane_horizontal":
            out[field] = _pick(VANES_HORIZONTAL, field, v)
        elif field == "target_temperature":
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                raise InvalidRequest(f"{field}: must be a number")
            t = float(v)
            if not TEMPERATURE_MIN <= t <= TEMPERATURE_MAX or (t * 2) != int(t * 2):
                raise InvalidRequest(
                    f"{field}: must be {TEMPERATURE_MIN:g}..{TEMPERATURE_MAX:g} in steps of 0.5"
                )
            out[field] = t
    return out


def apply_to_changeset(cs, changes: dict[str, Any]) -> None:
    setters = {
        "power": cs.set_power,
        "mode": cs.set_mode,
        "target_temperature": cs.set_temperature,
        "fan_speed": cs.set_fan_speed,
        "vane_vertical": cs.set_vertical_vane,
        "vane_horizontal": cs.set_horizontal_vane,
        "power_saving": cs.set_power_saving,
    }
    for field, value in changes.items():
        setters[field](value)


def describe(changes: dict[str, Any]) -> dict[str, Any]:
    """The validated changes in API names, for responses and logs."""
    names = {
        "power": lambda v: v == PowerOnOff.ON,
        "mode": mode_name,
        "fan_speed": lambda v: _name(FAN_SPEEDS, v),
        "vane_vertical": lambda v: _name(VANES_VERTICAL, v),
        "vane_horizontal": lambda v: _name(VANES_HORIZONTAL, v),
    }
    return {k: names.get(k, lambda x: x)(v) for k, v in changes.items()}
