# CLAUDE.md

Local monitoring and control of Mitsubishi air conditioners via their MAC-577IF-E Wi-Fi
adapters, using [pymitsubishi](https://github.com/pymitsubishi/pymitsubishi) (pinned in
`requirements.txt`). One service: Prometheus `/metrics`, a JSON control API and a web page.

**This repo is public.** Never commit IPs, hostnames, serials, MACs, internal endpoints,
usernames, tokens or deployment details. Those live in gitignored files: `config.yaml`
(real units) and `CLAUDE.local.md` (deployment notes). Examples use 192.0.2.0/24.

## Layout
- `mitsubishi_ac_exporter/`: `config.py` (YAML + env), `units.py` (poller thread per unit,
  cache, control), `state.py` (library objects ↔ API names, request validation),
  `metrics.py` (collector over the cache), `roomsensors.py` (optional ecowitt-exporter reader),
  `app.py` (Flask routes), `static/index.html` (vanilla web page), `__main__.py` (waitress).
- `probe.py`: read-only one-shot dump of a unit's state. `tests/`: pytest with a fake controller.
- Run locally: `.venv/bin/python -m mitsubishi_ac_exporter config.yaml`; tests: `.venv/bin/python -m pytest -q`.

## Protocol / library facts that matter
- Status poll takes ~0.2 s. Never send the `CONNECT` element (library default `connect=None`
  is correct): sending it rewrites the adapter's MELCloud setting.
- `get_unit_info()` is a separate HTTP GET `/unitinfo` (basic auth, library built-in creds):
  RSSI, firmware, adapter MAC. Poll it rarely (minutes).
- `sensors.inside_temperature_1_fine` = the AC's room reading; `inside_temperature_2` is a
  second sensor (leads when cooling, lags when heating). `outside_temperature` is the outdoor
  unit, 1 °C resolution, `None` only when the unit has no reading (seen present while off). `runtime_minutes` is a lifetime counter.
- `general.coarse_temperature` is garbage in fine mode; use `general.temperature` (property).
- Multi-splits: one indoor unit per outdoor unit is the **master**; its `energy.power_watt` /
  `energy.energy_hecto_watt_hour` are the **outdoor unit's** (compressor included), whichever
  rooms run. Other indoor units report only their own electronics (~6 W fan running, 1 W
  standby). Seen: master OFF → ~320 W while another bedroom unit heated and reported 6 W; the
  master's lifetime counter has thousands of kWh, the others tens. No per-room power/energy
  exists: aggregate `sum by (outdoor)`. An earlier "per-room share" reading was wrong.
  Indoor units on the same outdoor unit read the same `outside_temperature` (also while off).
- `energy.energy_hecto_watt_hour` is a
  **16-bit** lifetime counter in 100 Wh → wraps at 6553.5 kWh. Exported as a counter so
  `increase()` treats the wrap as a reset.
- Setting AUTO mode writes value 8; reading back may give a raw int instead of the enum
  (`try_enum_or_log` returns the int on unknown values). Every enum reader handles ints
  (`unknown_<n>` names).
- `MitsubishiChangeSet` mutates the controller's cached `state.general` in place → always
  `fetch_status()` immediately before building a changeset, under the per-unit lock.
  Results become visible ~5 s after a command (`wait_time_after_command`); the unit re-polls then.
- `set_current_temperature()` (feed an external room temp) disables the unit's own thermostat
  until a power cycle. Not used; do not add without an explicit decision from the user.
- Weak-signal units: first connects can time out; the library retries (up to ~25 s worst case).

## AC reading vs room sensor
The AC's own reading is biased (seen +2.7 °C while heating, ~−1 °C idle) and no fixed offset
works: show both, the room sensor (Ecowitt WH31, `sensor` label) as the truth.

## Metrics
Prefix `mitsubishi_ac_`, labels `unit` (config id), `room`, `outdoor` (outdoor unit group),
`sensor` (same label name as
ecowitt-exporter's `ecowitt_temp{sensor="chN"}` so PromQL can join on it). Enums are state
sets as gauges with an extra label (`mode{mode=...}`, `fan_speed{speed=...}`, ...). When a unit
has not polled successfully for 3 intervals + 30 s, only `up`, `poll_errors_total`, timestamps
and adapter info are exported (values go stale rather than repeat).

## Images
Docker Hub `mafonso/mitsubishi-ac-exporter:<git short sha>`. Build host details are in
`CLAUDE.local.md`.
