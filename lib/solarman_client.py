"""
Async Solarman inverter client for Homey Python runtime.
Uses V5Transport (pure asyncio) — required by the Homey sandbox.
Logic adapted from home_assistant_solarman (Apache License 2.0, see THIRD_PARTY_NOTICES.txt).
"""

import asyncio
import logging

from app.lib.v5_transport import V5Transport
from app.lib.parser import ParameterParser

log = logging.getLogger(__name__)

QUERY_RETRY_ATTEMPTS = 3
_RETRY_SLEEP_S = 3        # seconds between retry attempts (give logger time to recover)
MAX_REGISTERS_PER_REQUEST = 125  # Request the full JSON-defined range per call.
                                  # Solarman loggers may return fewer registers than requested
                                  # (partial response); _send_request advances by the actual
                                  # received count and loops until the full range is covered.
                                  # Using the full range avoids the pathological case where
                                  # smaller chunks (e.g. 50) cause the logger to return even
                                  # fewer registers (e.g. 7) than a large request (~58).

# Requests marked "optional": true in a definition (registers some units may not
# answer, e.g. the EV charger block 259-260): one try per poll, a failure doesn't fail
# the poll, and after this many failures in a row the block is only tried once every
# OPTIONAL_RETRY_EVERY polls — a unit without it isn't slowed down on every poll, and
# a block that failed on a busy stick (two local clients) comes back within minutes
# instead of freezing its values until the app restarts (1.4.21, issue #9).
OPTIONAL_MAX_FAILURES = 3
OPTIONAL_RETRY_EVERY = 10
# (logger serial, start, end) → consecutive failures / polls skipped since the last
# try. Module-level so they survive the poller rebuilding its client after an error.
_optional_failures: dict[tuple[int, int, int], int] = {}
_optional_skipped: dict[tuple[int, int, int], int] = {}


class SolarmanClient:

    def __init__(self, host: str, serial: int, port: int = 8899, slave_id: int = 1):
        self._host = host
        self._serial = int(serial)
        self._port = port
        self._slave_id = slave_id
        self._modbus: V5Transport | None = None
        self._parameter_definition: dict | None = None

    # ── Connection ────────────────────────────────────────────────────────────

    async def _connect(self) -> None:
        if self._modbus:
            return
        log.debug(f"Connecting to {self._host}:{self._port} serial={self._serial}")
        self._modbus = V5Transport(
            self._host,
            self._serial,
            port=self._port,
            slave=self._slave_id,
            timeout=8.0,
            exact_replies=bool((self._parameter_definition or {}).get("exact_replies")),
        )
        await self._modbus.connect()

    async def _disconnect(self) -> None:
        if self._modbus:
            try:
                await self._modbus.disconnect()
            except Exception:
                pass
            finally:
                self._modbus = None

    # ── Register I/O ──────────────────────────────────────────────────────────

    async def _send_request(self, params: ParameterParser, start: int, end: int, mb_fc: int) -> None:
        """Read registers [start..end], splitting into chunks ≤ MAX_REGISTERS_PER_REQUEST.

        Advances by the actual number of registers returned so partial responses
        (where the logger returns fewer than requested) are handled gracefully.
        If the logger returns 0 registers for a chunk, a ValueError is raised to
        trigger the normal retry / connection-error path.
        """
        addr = start
        while addr <= end:
            chunk = min(MAX_REGISTERS_PER_REQUEST, end - addr + 1)
            if mb_fc == 3:
                response = await self._modbus.read_holding_registers(register_addr=addr, quantity=chunk)
            elif mb_fc == 4:
                response = await self._modbus.read_input_registers(register_addr=addr, quantity=chunk)
            else:
                raise ValueError(f"Unsupported Modbus function code: {mb_fc}")
            received = len(response)
            if received == 0:
                raise ValueError(f"Register [{addr:#x}]: logger returned 0 registers")
            params.parse(response, addr, received)
            addr += received

    # ── Public async API ──────────────────────────────────────────────────────

    async def read_all(self) -> dict:
        """Read all registers defined in the loaded JSON. Returns {name: value}."""
        if not self._parameter_definition:
            raise ValueError("No definition loaded. Call load_definition() first.")

        try:
            params = ParameterParser(self._parameter_definition)
            requests = self._parameter_definition["requests"]

            for request in requests:
                start = request["start"]
                end = request["end"]
                mb_fc = request["mb_functioncode"]
                optional = bool(request.get("optional"))
                key = (self._serial, start, end)
                if optional and _optional_failures.get(key, 0) >= OPTIONAL_MAX_FAILURES:
                    skipped = _optional_skipped.get(key, 0) + 1
                    if skipped < OPTIONAL_RETRY_EVERY:
                        _optional_skipped[key] = skipped
                        continue
                    _optional_skipped.pop(key, None)  # backed off long enough: one try
                attempts = 1 if optional else QUERY_RETRY_ATTEMPTS

                success = False
                for attempt in range(attempts):
                    try:
                        await self._connect()
                        await self._send_request(params, start, end, mb_fc)
                        success = True
                        break
                    except Exception as e:
                        # debug: the final failure is reported once by the poller/device.
                        log.debug(
                            f"Query [{start:#x}-{end:#x}] attempt {attempt + 1}/{attempts} "
                            f"failed: {type(e).__name__}: {e}"
                        )
                        await self._disconnect()
                        if attempt < attempts - 1:
                            await asyncio.sleep(_RETRY_SLEEP_S)

                if optional:
                    if success:
                        if _optional_failures.pop(key, 0) >= OPTIONAL_MAX_FAILURES:
                            log.info(f"Optional registers [{start}-{end}] answered again")
                    else:
                        _optional_failures[key] = n = _optional_failures.get(key, 0) + 1
                        if n == OPTIONAL_MAX_FAILURES:  # once, not on every retry
                            log.warning(f"Optional registers [{start}-{end}] not answered "
                                        f"{n}x in a row — now tried every "
                                        f"{OPTIONAL_RETRY_EVERY} polls")
                    continue
                if not success:
                    raise ConnectionError(f"Failed to query registers [{start:#x}-{end:#x}] after {QUERY_RETRY_ATTEMPTS} attempts")

            return params.get_result()
        finally:
            # Ensures socket is closed on success, error, OR asyncio task cancellation.
            # CancelledError inherits from BaseException (not Exception) so the inner
            # except blocks above would miss it, leaving a half-open TCP connection.
            # The Solarman logger only accepts one connection at a time — a stale socket
            # blocks all polls for 15-20 min until the logger's idle timeout fires.
            await self._disconnect()

    async def test_connection(self) -> bool:
        """Test basic TCP connectivity by reading one register."""
        try:
            await self._connect()
            await self._modbus.read_holding_registers(register_addr=0x0003, quantity=1)
            return True
        except Exception as e:
            log.warning(f"Connection test failed: {e}")
            return False
        finally:
            await self._disconnect()

