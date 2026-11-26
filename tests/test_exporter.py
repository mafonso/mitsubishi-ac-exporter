import pytest
from pymitsubishi import DriveMode, PowerOnOff, VerticalWindDirection, WindSpeed
from pymitsubishi.mitsubishi_controller import MitsubishiChangeSet
from pymitsubishi.mitsubishi_parser import (
    AutoStates,
    EnergyStates,
    ErrorStates,
    GeneralStates,
    ParsedDeviceState,
    SensorStates,
)

from mitsubishi_ac_exporter import state
from mitsubishi_ac_exporter.app import create_app
from mitsubishi_ac_exporter.config import parse
from mitsubishi_ac_exporter.roomsensors import RoomSensors, parse as parse_room
from mitsubishi_ac_exporter.units import Unit


def device_state(**general):
    return ParsedDeviceState(
        general=GeneralStates(
            power_on_off=PowerOnOff.ON, drive_mode=DriveMode.HEATER, fine_temperature=21.5, **general
        ),
        sensors=SensorStates(
            inside_temperature_1_fine=20.5, inside_temperature_2=23.0, outside_temperature=None, runtime_minutes=100
        ),
        energy=EnergyStates(operating=True, power_watt=650, energy_hecto_watt_hour=54012),
        errors=ErrorStates(),
        auto_state=AutoStates(),
        serial="123",
        mac="aa:bb",
    )


class FakeController:
    def __init__(self, host):
        self.host = host
        self.state = device_state()
        self.fail = False
        self.applied = []
        self.fetches = 0

    def fetch_status(self, connect=None):
        assert connect is None  # never touch the MELCloud setting
        if self.fail:
            raise ConnectionError("timeout")
        self.fetches += 1
        return self.state

    def changeset(self):
        return MitsubishiChangeSet(self.state.general)

    def apply_changeset(self, cs):
        self.applied.append((cs.changes, cs.changes08, cs.desired_state))

    def get_unit_info(self):
        return {"Adaptor Information": {"Adaptor name": "MAC-577IF-E", "Application version": "37.00", "RSSI": -60.0},
                "Unit Information": {"Unit type": "RAC"}}


CFG = {"units": [{"id": "office", "name": "Office", "host": "192.0.2.1", "sensor": "ch3", "outdoor": "b"}]}


@pytest.fixture
def setup():
    cfg = parse(CFG, env={"CONTROL_TOKEN": "secret"})
    ctrls = {}

    def factory(host):
        ctrls[host] = FakeController(host)
        return ctrls[host]

    unit = Unit(cfg.units[0], 30, 300, controller_factory=factory)
    unit.refresh_soon = lambda *a, **k: None
    unit.poll()
    room = RoomSensors("http://x")
    client = create_app(cfg, [unit], room).test_client()
    return client, unit, ctrls["192.0.2.1"], room


def test_snapshot_handles_raw_ints():
    snap = state.snapshot(device_state(wind_speed=4))  # 4 is not a WindSpeed member
    assert snap["fan_speed"] == "unknown_4"
    s = device_state()
    s.general.drive_mode = 8  # AUTO as written by the library, read back as raw int
    assert state.snapshot(s)["mode"] == "auto"
    assert state.snapshot(device_state())["energy_kwh"] == pytest.approx(5401.2)


def test_parse_control():
    c = state.parse_control({"power": "on", "mode": "cool", "target_temperature": 22.5, "fan_speed": "auto"})
    assert c == {"power": PowerOnOff.ON, "mode": DriveMode.COOLER, "target_temperature": 22.5, "fan_speed": WindSpeed.AUTO}
    for bad in ({"mode": "warm"}, {"target_temperature": 22.3}, {"target_temperature": 40}, {"foo": 1}, [], {},
                {"target_temperature": True}, {"power": "maybe"}):
        with pytest.raises(state.InvalidRequest):
            state.parse_control(bad)


def test_metrics(setup):
    client, *_ = setup
    body = client.get("/metrics").get_data(as_text=True)
    lbl = 'outdoor="b",room="Office",sensor="ch3",unit="office"'
    assert f"mitsubishi_ac_up{{{lbl}}} 1.0" in body
    assert f'mitsubishi_ac_mode{{mode="heat",{lbl}}} 1.0' in body
    assert f'mitsubishi_ac_mode{{mode="cool",{lbl}}} 0.0' in body
    assert f"mitsubishi_ac_room_temperature_celsius{{{lbl}}} 20.5" in body
    assert f"mitsubishi_ac_energy_watt_hours_total{{{lbl}}} 5.4012e+06" in body
    assert f"mitsubishi_ac_wifi_rssi_dbm{{{lbl}}} -60.0" in body
    assert "mitsubishi_ac_outside_temperature_celsius{" not in body  # None while off: omitted


def test_offline_unit_drops_values(setup):
    client, unit, ctrl, _ = setup
    ctrl.fail = True
    unit.last_success -= 1000
    unit.poll()
    body = client.get("/metrics").get_data(as_text=True)
    assert 'mitsubishi_ac_up{outdoor="b",room="Office",sensor="ch3",unit="office"} 0.0' in body
    assert "mitsubishi_ac_room_temperature_celsius{" not in body
    assert "mitsubishi_ac_poll_errors_total" in body
    v = client.get("/api/units/office").get_json()
    assert v["online"] is False and v["stale"] is True and "timeout" in v["error"]


def test_api_and_room_sensor(setup):
    client, _, _, room = setup
    room.values = parse_room('ecowitt_temp{sensor="ch3",unit="c",location="x"} 19.4\n'
                             'ecowitt_humidity{sensor="ch3",unit="%",location="x"} 55\n')
    import time
    room.updated = time.time()
    d = client.get("/api/units").get_json()
    assert d["control_enabled"] is True
    u = d["units"][0]
    assert u["state"]["target_temperature"] == 21.5
    assert u["room_sensor"]["temperature"] == 19.4 and u["room_sensor"]["humidity"] == 55
    assert client.get("/api/units/nope").status_code == 404


def test_control_auth_and_apply(setup):
    client, _, ctrl, _ = setup
    assert client.post("/api/units/office", json={"power": False}).status_code == 401
    assert client.post("/api/units/office", json={"power": False},
                       headers={"Authorization": "Bearer wrong"}).status_code == 401
    h = {"Authorization": "Bearer secret"}
    assert client.post("/api/units/office", json={"mode": "warm"}, headers=h).status_code == 400
    before = ctrl.fetches
    r = client.post("/api/units/office", json={"target_temperature": 23, "vane_vertical": "swing"}, headers=h)
    assert r.status_code == 200, r.get_json()
    assert r.get_json()["applied"] == {"target_temperature": 23.0, "vane_vertical": "swing"}
    assert ctrl.fetches == before + 1  # fresh state fetched before building the changeset
    (_, _, desired), = ctrl.applied
    assert desired.temperature == 23.0 and desired.vertical_wind_direction == VerticalWindDirection.SWING


def test_control_disabled_without_token():
    cfg = parse(CFG, env={})
    unit = Unit(cfg.units[0], 30, 300, controller_factory=FakeController)
    client = create_app(cfg, [unit]).test_client()
    assert client.post("/api/units/office", json={"power": True},
                       headers={"Authorization": "Bearer "}).status_code == 403


def test_config_validation():
    with pytest.raises(ValueError):
        parse({"units": []}, env={})
    with pytest.raises(ValueError):
        parse({"units": [{"id": "A B", "host": "x"}]}, env={})
    with pytest.raises(ValueError):
        parse({"units": [{"id": "a", "host": "x"}, {"id": "a", "host": "y"}]}, env={})
