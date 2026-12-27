"""
Shared polling coordinator — one TCP connection per Solarman logger serial.
Both the inverter device and battery device subscribe to the same poll loop.
"""

import asyncio
import contextlib
import logging
import os

from app.lib import debug
from app.lib.hybrid_units import UnitDetector

_LOGGER = logging.getLogger(__name__)

_registry: dict[int, "SharedPoller"] = {}
_definitions_cache: dict[str, dict] = {}  # model → parsed JSON, loaded once per process


def get_or_create(serial: int, *, host: str, port: int,
                  slave_id: int, model: str, interval: int) -> "SharedPoller":
    if serial not in _registry:
        _registry[serial] = SharedPoller(serial)
    p = _registry[serial]
    p.reconfigure(host=host, port=port, slave_id=slave_id,
                  model=model, interval=interval)
    return p


def release(serial: int, callback) -> None:
    p = _registry.get(serial)
    if p:
        p.unsubscribe(callback)
        if not p.has_subscribers():
            p.stop()
            _registry.pop(serial, None)


def release_callback(callback) -> None:
    """Blind detach — removes callback from every poller in the registry.
    Used by device._detach_poller() so a corrupted or missing serial setting
    never leaves a zombie callback running after device deletion or reconfigure."""
    for serial in list(_registry):
        p = _registry[serial]
        p.unsubscribe(callback)
        if not p.has_subscribers():
            p.stop()
            _registry.pop(serial, None)


@contextlib.asynccontextmanager
async def exclusive(serial: int):
    """Hold off this logger's poller while pairing/repair talks to the logger
    directly — LSW3 loggers drop one of two concurrent TCP clients."""
    p = _registry.get(serial)
    if p is None:
        yield
        return
    async with p.lock:
        yield


class SharedPoller:

    def __init__(self, serial: int):
        self.serial = serial
        self._host: str = ""
        self._port: int = 8899
        self._slave_id: int = 1
        self._model: str = "deye_string"
        self._interval: int = 60
        self._client = None
        self._subscribers: list = []
        self._task: asyncio.Task | None = None
        self.units = UnitDetector()  # 10x readings, deye_hybrid only
        self.lock = asyncio.Lock()  # held during each poll and by exclusive()

    def reconfigure(self, *, host: str, port: int, slave_id: int,
                    model: str, interval: int) -> None:
        changed = (host != self._host or port != self._port or
                   slave_id != self._slave_id or model != self._model)
        self._host = host
        self._port = port
        self._slave_id = slave_id
        self._model = model
        self._interval = interval
        if changed:
            self._client = None

    def subscribe(self, cb) -> None:
        if cb not in self._subscribers:
            self._subscribers.append(cb)
        self._ensure_running()

    def unsubscribe(self, cb) -> None:
        self._subscribers = [s for s in self._subscribers if s != cb]

    def has_subscribers(self) -> bool:
        return bool(self._subscribers)

    def stop(self) -> None:
        if self._task and not self._task.done():
            self._task.cancel()
        self._task = None
        self._client = None

    def _ensure_running(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._loop())

    def _build_client(self):
        import json
        from app.lib.solarman_client import SolarmanClient
        if self._model not in _definitions_cache:
            defs_dir = os.path.join(os.path.dirname(__file__), "..", "inverter_definitions")
            json_path = os.path.join(defs_dir, f"{self._model}.json")
            with open(json_path, encoding="utf-8") as f:
                _definitions_cache[self._model] = json.load(f)
        client = SolarmanClient(self._host, self.serial,
                                port=self._port, slave_id=self._slave_id)
        client._parameter_definition = _definitions_cache[self._model]
        return client

    async def _loop(self) -> None:
        # Tag everything this task logs (transport, client) with the logger serial,
        # so per-device "Debug logging" can show just this logger — see lib/debug.py.
        debug.scope.set(str(self.serial))
        _LOGGER.info(f"SharedPoller start serial={self.serial} host={self._host}")
        while self._subscribers:
            try:
                # Hard cap: one poll must complete within 120 s regardless of internal timeouts.
                # Guards against half-open TCP connections that block drain() or readexactly().
                async with self.lock:
                    await asyncio.wait_for(self._poll(), timeout=120)
            except TimeoutError:
                _LOGGER.warning(f"SharedPoller poll hard-timeout serial={self.serial} — resetting client")
                self._client = None
                # Reason travels with the callback so the device can put it in its own
                # log line — self.log() output is what a submitted diagnostic report
                # actually captures, not this module's logging.warning() calls.
                timeout_err = TimeoutError("poll hard-timeout (120s)")
                for cb in list(self._subscribers):
                    try:
                        await cb(None, timeout_err)
                    except Exception as e:
                        _LOGGER.debug(f"SharedPoller subscriber error after timeout: {e}")
            except asyncio.CancelledError:
                break
            except Exception as e:
                _LOGGER.warning(f"SharedPoller unexpected loop error serial={self.serial}: {e}")
            try:
                await asyncio.sleep(self._interval)
            except asyncio.CancelledError:
                break
        _LOGGER.info(f"SharedPoller stop serial={self.serial}")

    async def _poll(self) -> None:
        error: Exception | None = None
        try:
            if not self._client:
                # _build_client does file I/O — keep inside try so FileNotFoundError
                # or JSON parse errors don't escape and kill the background task.
                self._client = self._build_client()
            values = await self._client.read_all()
            if self._model == "deye_hybrid":
                values = self.units.apply(values)
        except Exception as e:
            # Debug, not warning: a PV-powered logger fails every poll all night, and
            # lib/debug.py sends every warning to the ~100-line diagnostic report. The
            # device logs the outcome itself ("night offline", "Connection failed").
            _LOGGER.debug(f"SharedPoller poll error serial={self.serial}: {e}")
            self._client = None
            values = None
            error = e

        for cb in list(self._subscribers):
            try:
                await cb(values, error)
            except Exception as e:
                _LOGGER.debug(f"SharedPoller subscriber error: {e}")
