"""Prometheus collector that renders the cached unit snapshots. Scrapes never hit the devices."""

from __future__ import annotations

from prometheus_client.core import CounterMetricFamily, GaugeMetricFamily, InfoMetricFamily

from . import state

P = "mitsubishi_ac_"
LABELS = ["unit", "room", "sensor", "outdoor"]


def _labels(u) -> list[str]:
    return [u.cfg.id, u.cfg.name, u.cfg.sensor, u.cfg.outdoor]


class UnitCollector:
    def __init__(self, units):
        self.units = units

    def describe(self):
        return []  # unchecked collector: families depend on what the devices report

    def collect(self):
        g = {}

        def gauge(name, doc, extra=()):
            if name not in g:
                g[name] = GaugeMetricFamily(P + name, doc, labels=LABELS + list(extra))
            return g[name]

        up = gauge("up", "1 if the last poll of the unit succeeded")
        last_ok = gauge("last_poll_success_timestamp_seconds", "Unix time of the last successful poll")
        dur = gauge("poll_duration_seconds", "Duration of the last successful status poll")
        errors = CounterMetricFamily(P + "poll_errors", "Failed status polls", labels=LABELS)
        energy = CounterMetricFamily(
            P + "energy_watt_hours",
            "Lifetime energy reported by the unit, same multi-split caveat as power_watts (100 Wh resolution; wraps at 6553.5 kWh)",
            labels=LABELS,
        )
        runtime = CounterMetricFamily(P + "runtime_seconds", "Lifetime operating time reported by the unit", labels=LABELS)
        info = InfoMetricFamily(P + "adapter", "Wi-Fi adapter and unit details", labels=LABELS)

        for u in self.units:
            lv = _labels(u)
            up.add_metric(lv, 1 if u.online else 0)
            errors.add_metric(lv, u.poll_errors)
            if u.last_success is not None:
                last_ok.add_metric(lv, u.last_success)
            if u.unit_info:
                ui = u.unit_info
                if ui.get("rssi") is not None:
                    gauge("wifi_rssi_dbm", "Wi-Fi signal strength of the adapter").add_metric(lv, ui["rssi"])
                info.add_metric(
                    lv,
                    {
                        k: str(v)
                        for k, v in {
                            "model": ui.get("model"),
                            "indoor_model": u.cfg.model or None,
                            "firmware": ui.get("firmware"),
                            "unit_type": ui.get("unit_type"),
                            "cloud": ui.get("cloud"),
                            "serial": u.data.get("serial"),
                            "mac": u.data.get("mac"),
                        }.items()
                        if v is not None
                    },
                )
            if not u.fresh():
                continue  # no current values: let the series go stale instead of repeating old ones
            if u.poll_seconds is not None:
                dur.add_metric(lv, u.poll_seconds)
            d = u.data

            def num(name, key, doc, d=d, lv=lv):
                v = d.get(key)
                if v is not None:
                    gauge(name, doc).add_metric(lv, float(v))

            def flag(name, key, doc, d=d, lv=lv):
                if key in d:
                    gauge(name, doc).add_metric(lv, 1 if d[key] else 0)

            def stateset(name, key, label, values, doc, d=d, lv=lv):
                if key not in d:
                    return
                current = d[key]
                fam = gauge(name, doc, [label])
                names = list(values)
                if current not in names:
                    names.append(current)  # unknown_<n>: still visible
                for n in names:
                    fam.add_metric(lv + [n], 1 if n == current else 0)

            flag("power_on", "power", "1 if the unit is switched on")
            stateset("mode", "mode", "mode", state.MODES, "Operating mode (1 for the current one)")
            num("target_temperature_celsius", "target_temperature", "Target temperature")
            num("room_temperature_celsius", "room_temperature", "Room temperature measured by the indoor unit")
            num(
                "room_temperature_2_celsius",
                "room_temperature_2",
                "Second indoor unit temperature sensor (leads when cooling, lags when heating)",
            )
            num("outside_temperature_celsius", "outside_temperature", "Outdoor unit temperature sensor, relayed by each indoor unit on it")
            stateset("fan_speed", "fan_speed", "speed", state.FAN_SPEEDS, "Fan speed setting (1 for the current one)")
            stateset("vane_vertical", "vane_vertical", "position", state.VANES_VERTICAL, "Vertical vane setting")
            stateset("vane_horizontal", "vane_horizontal", "position", state.VANES_HORIZONTAL, "Horizontal vane setting")
            stateset("auto_mode", "auto_mode", "state", state.AUTO_MODES, "What AUTO mode is currently doing")
            flag("power_saving", "power_saving", "1 if power saving (econo cool) is on")
            flag("operating", "operating", "1 while the unit reports it is operating")
            num("power_watts", "power_watts", "Electrical power reported by the unit; on a multi-split the master indoor unit reports the outdoor unit's, the others only their own electronics")
            num("error_code", "error_code", "Unit error code (32768 = 0x8000 = no error)")
            flag("abnormal", "abnormal", "1 if the unit reports an error code")
            if "remote_lock" in d:
                fam = gauge("remote_lock", "1 if the IR remote is locked for this function", ["function"])
                for fn, locked in d["remote_lock"].items():
                    fam.add_metric(lv + [fn], 1 if locked else 0)
            if d.get("energy_kwh") is not None:
                energy.add_metric(lv, d["energy_kwh"] * 1000)
            if d.get("runtime_minutes") is not None:
                runtime.add_metric(lv, d["runtime_minutes"] * 60)

        yield from g.values()
        yield errors
        yield energy
        yield runtime
        yield info
