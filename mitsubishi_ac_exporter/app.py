"""HTTP: /metrics, /api/units, /healthz and the web page."""

from __future__ import annotations

import hmac
import logging
from importlib import resources

from flask import Flask, Response, jsonify, request
from prometheus_client import CollectorRegistry, Counter, generate_latest
from prometheus_client import gc_collector, platform_collector, process_collector
from prometheus_client.exposition import CONTENT_TYPE_LATEST

from . import state
from .config import Config
from .metrics import UnitCollector
from .roomsensors import RoomSensors
from .units import Unit

log = logging.getLogger(__name__)


def create_app(cfg: Config, units: list[Unit], room_sensors: RoomSensors | None = None) -> Flask:
    app = Flask(__name__)
    app.json.sort_keys = False
    by_id = {u.cfg.id: u for u in units}

    registry = CollectorRegistry()
    process_collector.ProcessCollector(registry=registry)
    platform_collector.PlatformCollector(registry=registry)
    gc_collector.GCCollector(registry=registry)
    registry.register(UnitCollector(units))
    commands = Counter(
        "mitsubishi_ac_commands",
        "Control requests by result",
        ["unit", "result"],
        registry=registry,
    )

    def unit_view(u: Unit) -> dict:
        v = u.view()
        if room_sensors is not None:
            v["room_sensor"] = room_sensors.get(u.cfg.sensor)
        return v

    def err(status: int, msg: str):
        return jsonify({"error": msg}), status

    @app.get("/")
    def index():
        html = resources.files(__package__).joinpath("static/index.html").read_text(encoding="utf-8")
        return Response(html, mimetype="text/html")

    @app.get("/metrics")
    def metrics():
        return Response(generate_latest(registry), mimetype=CONTENT_TYPE_LATEST)

    @app.get("/healthz")
    def healthz():
        # healthy while the service runs; devices being offline is reported, not fatal
        return jsonify({"ok": True, "units_online": sum(u.online for u in units), "units": len(units)})

    @app.get("/api/units")
    def list_units():
        return jsonify({"control_enabled": cfg.control_enabled, "units": [unit_view(u) for u in units]})

    @app.get("/api/units/<uid>")
    def get_unit(uid):
        u = by_id.get(uid)
        if u is None:
            return err(404, f"unknown unit {uid!r}")
        return jsonify(unit_view(u))

    @app.post("/api/units/<uid>")
    def control_unit(uid):
        u = by_id.get(uid)
        if u is None:
            return err(404, f"unknown unit {uid!r}")
        if not cfg.control_enabled:
            return err(403, "control is disabled (CONTROL_TOKEN is not set)")
        auth = request.headers.get("Authorization", "")
        token = auth[7:].strip() if auth[:7].lower() == "bearer " else ""
        if not hmac.compare_digest(token.encode(), cfg.control_token.encode()):
            commands.labels(uid, "unauthorized").inc()
            return err(401, "missing or wrong bearer token")
        try:
            changes = state.parse_control(request.get_json(silent=True))
        except state.InvalidRequest as e:
            commands.labels(uid, "invalid").inc()
            return err(400, str(e))
        try:
            u.control(changes)
        except Exception as e:
            commands.labels(uid, "error").inc()
            log.warning("%s: command failed: %s", uid, e)
            return err(502, f"device error: {type(e).__name__}: {e}")
        commands.labels(uid, "ok").inc()
        return jsonify(
            {
                "ok": True,
                "applied": state.describe(changes),
                "note": "the unit reports the new state after a few seconds; the cache refreshes then",
                "unit": unit_view(u),
            }
        )

    return app
