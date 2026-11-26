# mitsubishi-ac-exporter

Prometheus exporter, JSON control API and a small web page for Mitsubishi air conditioners
with **MAC-577IF-E** Wi-Fi adapters. It talks to the adapters over the local network with
[pymitsubishi](https://github.com/pymitsubishi/pymitsubishi), not through MELCloud, and it
leaves the adapter's MELCloud setting untouched.

- A poller thread per unit refreshes a cache every 30 s; `/metrics` serves the cache, so scrapes never touch the devices.
- `GET /api/units`, `GET /api/units/<id>`: current state as JSON.
- `POST /api/units/<id>`: control (needs `Authorization: Bearer $CONTROL_TOKEN`; control is off when the variable is unset).
- `/`: web page with every unit, optional room-sensor readings, and controls once you enter the token.
- `/healthz`.

## Run

```sh
cp config.example.yaml config.yaml   # edit: your units
pip install -r requirements.txt
CONTROL_TOKEN=change-me python -m mitsubishi_ac_exporter config.yaml
```

Docker:

```sh
docker run -p 8089:8089 -v $PWD/config.yaml:/config/config.yaml:ro \
  -e CONTROL_TOKEN=change-me mafonso/mitsubishi-ac-exporter:<tag>
```

Environment: `CONTROL_TOKEN`, `PORT` (default 8089), `LOG_LEVEL`, `CONFIG` (path when not passed
as an argument; default `/config/config.yaml`), `ROOM_SENSORS_URL`.

## Configuration

See [config.example.yaml](config.example.yaml). Each unit has an `id` (URL and `unit` label),
a `name` (`room` label), the adapter `host`, optionally `outdoor` (which outdoor unit it is on,
for multi-splits; `outdoor` label) and `model`, and optionally `sensor`, the channel of a room
sensor in [ecowitt-exporter](https://github.com/mafonso/ecowitt-exporter). With
`room_sensors.url` set, the API and web page show that sensor's temperature and humidity next
to the AC's own reading, which is often off by 1–3 °C.

## Control API

```sh
curl -X POST http://host:8089/api/units/office \
  -H "Authorization: Bearer $CONTROL_TOKEN" -H 'Content-Type: application/json' \
  -d '{"power": true, "mode": "heat", "target_temperature": 21.5}'
```

| Field | Values |
|---|---|
| `power` | `true` / `false` (or `"on"` / `"off"`) |
| `mode` | `heat`, `cool`, `dry`, `fan`, `auto` |
| `target_temperature` | 16–31, steps of 0.5 |
| `fan_speed` | `auto`, `1`–`5` |
| `vane_vertical` | `auto`, `1`–`5`, `swing` |
| `vane_horizontal` | `auto`, `far_left`, `left`, `center`, `right`, `far_right`, `left_center`, `center_right`, `left_right`, `left_center_right`, `swing` |
| `power_saving` | `true` / `false` |

Any subset of fields can be sent. The unit reports the new state about 5 s after a command,
and the cache refreshes then.

## Metrics

All metrics have the labels `unit`, `room`, `sensor` and `outdoor`.

| Metric | |
|---|---|
| `mitsubishi_ac_up` | 1 if the last poll succeeded |
| `mitsubishi_ac_power_on` | 1 when switched on |
| `mitsubishi_ac_mode{mode}` | state set: heat/cool/dry/fan/auto |
| `mitsubishi_ac_target_temperature_celsius` | target |
| `mitsubishi_ac_room_temperature_celsius` | indoor unit's room reading |
| `mitsubishi_ac_room_temperature_2_celsius` | second indoor unit sensor |
| `mitsubishi_ac_outside_temperature_celsius` | outdoor unit, as seen by this indoor unit (absent while off) |
| `mitsubishi_ac_power_watts` | live electrical power the unit attributes to itself (see multi-splits below) |
| `mitsubishi_ac_energy_watt_hours_total` | lifetime energy attributed to this indoor unit (100 Wh resolution, wraps at 6553.5 kWh: use `increase()`) |
| `mitsubishi_ac_runtime_seconds_total` | lifetime operating time |
| `mitsubishi_ac_operating` | 1 while the unit reports operating |
| `mitsubishi_ac_fan_speed{speed}`, `mitsubishi_ac_vane_vertical{position}`, `mitsubishi_ac_vane_horizontal{position}` | state sets |
| `mitsubishi_ac_auto_mode{state}` | what AUTO is doing: off/switching/auto_heating/auto_cooling |
| `mitsubishi_ac_power_saving` | econo mode |
| `mitsubishi_ac_remote_lock{function}` | IR remote locks: power/mode/temperature |
| `mitsubishi_ac_error_code`, `mitsubishi_ac_abnormal` | unit error code (0x8000 = none) |
| `mitsubishi_ac_wifi_rssi_dbm` | adapter signal |
| `mitsubishi_ac_adapter_info{model,indoor_model,firmware,unit_type,cloud,serial,mac}` | adapter details |
| `mitsubishi_ac_poll_duration_seconds`, `mitsubishi_ac_last_poll_success_timestamp_seconds`, `mitsubishi_ac_poll_errors_total` | poller health |
| `mitsubishi_ac_commands_total{unit,result}` | control requests |

Example: compare the AC's reading with the room sensor:

```promql
mitsubishi_ac_room_temperature_celsius
  - on(sensor) ecowitt_temp{unit="c"}
```

### Multi-splits

On a multi-split each indoor unit has its own adapter and reports its own power and energy
figures, not the outdoor unit's total. With two indoor units on one outdoor unit, one heating
reported ~750 W and the idle one 1 W, and their lifetime counters differ by thousands of kWh.
The figures look like each indoor unit's share of the outdoor unit's consumption (it includes
the compressor); whether the shares add up exactly to the outdoor unit's real draw is not
verified. Set `outdoor` per unit to sum per outdoor unit:

```promql
sum by (outdoor) (mitsubishi_ac_power_watts)
sum by (outdoor) (increase(mitsubishi_ac_energy_watt_hours_total[1d])) / 1000
```

`probe.py <host>...` prints one unit's raw state as JSON (read-only).

## Notes

- Never sends the `CONNECT` element, so the adapter's MELCloud setting stays as it is.
- `set_current_temperature` (feeding an external temperature to the unit) is deliberately not exposed: it disables the unit's own thermostat until a power cycle.
