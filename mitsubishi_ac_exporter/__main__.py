"""Entry point: python -m mitsubishi_ac_exporter [config.yaml]"""

import logging
import os
import sys

from waitress import serve

from .app import create_app
from .config import load
from .roomsensors import RoomSensors
from .units import Unit


def main() -> None:
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    # pymitsubishi logs unknown protocol values at INFO; keep them, but not its debug chatter
    logging.getLogger("pymitsubishi").setLevel(os.environ.get("LIBRARY_LOG_LEVEL", "INFO").upper())
    path = sys.argv[1] if len(sys.argv) > 1 else os.environ.get("CONFIG", "/config/config.yaml")
    cfg = load(path)
    log = logging.getLogger("mitsubishi_ac_exporter")
    log.info(
        "%d units, poll every %gs, control %s, room sensors %s",
        len(cfg.units),
        cfg.poll_interval,
        "enabled" if cfg.control_enabled else "disabled",
        "on" if cfg.room_sensors_url else "off",
    )

    units = [Unit(u, cfg.poll_interval, cfg.unit_info_interval) for u in cfg.units]
    for u in units:
        u.start()
    room = None
    if cfg.room_sensors_url:
        room = RoomSensors(cfg.room_sensors_url, cfg.room_sensors_interval)
        room.start()

    serve(create_app(cfg, units, room), host=cfg.listen_host, port=cfg.port, threads=8, ident=None)


if __name__ == "__main__":
    main()
