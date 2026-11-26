"""Per-unit poller: one thread per AC keeps a cached snapshot; commands share its lock."""

from __future__ import annotations

import logging
import threading
import time
from typing import Any, Callable

from pymitsubishi import MitsubishiController

from . import state
from .config import UnitConfig

log = logging.getLogger(__name__)

# Device results become visible ~5 s after a command (MitsubishiController.wait_time_after_command).
REFRESH_AFTER_COMMAND = MitsubishiController.wait_time_after_command + 1


class Unit:
    def __init__(
        self,
        cfg: UnitConfig,
        poll_interval: float,
        unit_info_interval: float,
        controller_factory: Callable[[str], Any] = MitsubishiController.create,
        clock: Callable[[], float] = time.time,
    ):
        self.cfg = cfg
        self.poll_interval = poll_interval
        self.unit_info_interval = unit_info_interval
        self._factory = controller_factory
        self._clock = clock
        self._ctrl = None
        self._lock = threading.Lock()  # serialises all traffic to the device
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

        # cache, read by /metrics and the API (replaced as a whole, never mutated)
        self.data: dict[str, Any] = {}
        self.unit_info: dict[str, Any] = {}
        self.online = False
        self.last_error: str | None = None
        self.last_poll: float | None = None
        self.last_success: float | None = None
        self.poll_seconds: float | None = None
        self.poll_errors = 0
        self._next_unit_info = 0.0

    # --- device access (callers hold self._lock) ---

    def _controller(self):
        if self._ctrl is None:
            self._ctrl = self._factory(self.cfg.host)
        return self._ctrl

    def _fetch(self):
        # connect=None (default): never send CONNECT, it rewrites the MELCloud setting.
        return self._controller().fetch_status()

    # --- polling ---

    def poll(self) -> None:
        t0 = time.monotonic()
        with self._lock:
            try:
                parsed = self._fetch()
                snap = state.snapshot(parsed)
            except Exception as e:  # network errors, parse errors: keep polling
                self.poll_errors += 1
                self.online = False
                self.last_error = f"{type(e).__name__}: {e}"
                self.last_poll = self._clock()
                log.warning("%s: poll failed: %s", self.cfg.id, self.last_error)
                return
            self.data = snap
            self.online = True
            self.last_error = None
            self.last_poll = self.last_success = self._clock()
            self.poll_seconds = time.monotonic() - t0

            if self._clock() >= self._next_unit_info:
                self._next_unit_info = self._clock() + self.unit_info_interval
                try:
                    self.unit_info = _unit_info(self._controller().get_unit_info())
                except Exception as e:
                    log.info("%s: unit info failed: %s", self.cfg.id, e)

    def _run(self) -> None:
        while not self._stop.is_set():
            self.poll()
            self._wake.wait(self.poll_interval)
            self._wake.clear()

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name=f"poll-{self.cfg.id}", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def refresh_soon(self, delay: float = REFRESH_AFTER_COMMAND) -> None:
        t = threading.Timer(delay, self._wake.set)
        t.daemon = True
        t.start()

    # --- control ---

    def control(self, changes: dict[str, Any]) -> None:
        """Apply validated changes (from state.parse_control). Raises on device errors."""
        with self._lock:
            # MitsubishiChangeSet edits the cached state in place: start from fresh state,
            # otherwise a stale cache would write back old values for untouched fields.
            self._fetch()
            cs = self._controller().changeset()
            state.apply_to_changeset(cs, changes)
            if not cs.empty:
                self._controller().apply_changeset(cs)
        log.info("%s: applied %s", self.cfg.id, state.describe(changes))
        self.refresh_soon()

    # --- views ---

    def stale_after(self) -> float:
        return 3 * self.poll_interval + 30

    def fresh(self) -> bool:
        """True while the cached state is recent enough to export as current."""
        return self.last_success is not None and self._clock() - self.last_success < self.stale_after()

    def view(self) -> dict[str, Any]:
        return {
            "id": self.cfg.id,
            "name": self.cfg.name,
            "sensor": self.cfg.sensor or None,
            "outdoor": self.cfg.outdoor or None,
            "model": self.cfg.model or None,
            "online": self.online,
            "stale": not self.fresh(),
            "last_poll": self.last_poll,
            "last_success": self.last_success,
            "error": self.last_error,
            "state": self.data,
            "adapter": self.unit_info,
        }


def _unit_info(raw: dict[str, Any]) -> dict[str, Any]:
    a = raw.get("Adaptor Information", {})
    u = raw.get("Unit Information", raw.get("Unit Info", {}))
    return {
        k: v
        for k, v in {
            "model": a.get("Adaptor name"),
            "firmware": a.get("Application version"),
            "release": a.get("Release version"),
            "rssi": a.get("RSSI"),
            "wifi_channel": a.get("Channel"),
            "cloud": a.get("Server operation"),
            "cloud_status": a.get("Server communication status"),
            "unit_type": u.get("Unit type"),
        }.items()
        if v is not None
    }
