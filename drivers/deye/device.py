"""
Deye device — inverter or battery.
Device type is stored in the 'device_type' setting ('inverter' or 'battery').
Both types subscribe to a SharedPoller so only one TCP connection is used per logger.

Night mode (astral sunrise/sunset) applies only to string/micro inverter devices:
their PV-powered logger is expected offline, so failed polls are not errors. The
poller keeps its normal interval. Hybrid devices keep polling through the night to
track SOC and discharge.
"""

import asyncio
import re
import logging
import os
import time
from datetime import datetime, UTC

from astral import LocationInfo
from astral.sun import sun

from homey.device import Device
from app.lib.capability_map import (
    get_sensor_capability_map, BATTERY_CAPS, GRID_METER_CAPS, GRID_CAP_REMAP,
    PV_DETAIL_CAPS, AC_DETAIL_CAPS, DETAIL_CAP_TITLES, capability_title,
    BATTERY_SPLIT_CAP_TITLES, BATTERY_LEGACY_CAP, BATTERY_LEGACY_TITLE, BATTERY_ENERGY_TITLE,
    HOUSE_CAP_TITLES,
)
from app.drivers.deye.driver import _DERIVED_PV_POWER_MODELS, HYBRID_MODELS, STRING_CT_CAPS
from app.lib import shared_poller as _poller_mod
from app.lib.fault_codes import decode_alert as _decode_alert
from app.lib import debug
from app.lib.local_time import local_date, real_tz_name, resolve_tz
from app.lib.solar_summary import MonthEnergy

_LOGGER = logging.getLogger(__name__)

_UNSET = object()  # sentinel distinguishing "no value passed" from an explicit None

RESTORE_BUTTON_CAP = "button.restore_capabilities"
REMOVE_CT_BUTTON_CAP = "button.remove_ct_capabilities"

# Settings that change how the shared logger poller connects/parses. All devices of
# one logger (inverter, battery, grid meter) must agree on them — see
# apply_connection_settings.
_CONNECTION_KEYS = ("host", "loggerSerial", "port", "slaveId", "model", "pollingInterval")

# Daily counters of string/micro inverters. Their PV-powered logger is off all night
# and the inverter only zeroes these when it wakes up, so until then they show
# yesterday's totals — see _maybe_reset_daily. Held at 0 until power > _PRODUCTION_STOP_W.
_DAILY_CAPS = (
    "meter_power.today", "meter_power.today_load",
    "meter_power.today_import", "meter_power.today_export",
)

_WARN_THRESHOLD  = 3          # consecutive failures before set_warning (~3 min at 60 s polling)
_ERROR_THRESHOLD = 120        # consecutive failures before set_unavailable (~2 h at 60 s polling)

# Diagnostic reports submitted from the Homey app only include the last ~100
# lines of stdout. A "poll ok" line on every single poll (every 35-60 s) fills
# that budget in under 2 hours, pushing the actual failure out of the report.
# Routine heartbeat lines are throttled to this interval; state transitions
# (error, recovery, night enter/exit) always log immediately regardless.
_HEARTBEAT_INTERVAL_S = 15 * 60
_DEBUG_SETTING_MAX_S = 60 * 60   # "Debug logging" setting switches itself off after this

# Production started/stopped hysteresis: at dusk (and in heavy cloud) solar power
# hovers around a few watts, and a single threshold fired stopped/started every poll.
_PRODUCTION_STOP_W  = 5.0    # stopped when at or below
_PRODUCTION_START_W = 25.0   # started again only above


# Capabilities zeroed on the inverter device at night
_INVERTER_NIGHT_ZERO = frozenset({
    "measure_power",
    "measure_power.pv1", "measure_power.pv2",
    "measure_power.pv3", "measure_power.pv4",
    "measure_power.load", "measure_power.grid", "measure_power.micro",
    "measure_power.solar",
    "measure_voltage.pv1", "measure_voltage.pv2",
    "measure_voltage.pv3", "measure_voltage.pv4",
    "measure_voltage.grid",
    "measure_voltage.l1", "measure_voltage.l2", "measure_voltage.l3",
    "measure_current.pv1", "measure_current.pv2",
    "measure_current.pv3", "measure_current.pv4",
    "measure_current.grid",
    "measure_current.l1", "measure_current.l2", "measure_current.l3",
    "measure_frequency",
    "measure_temperature",
})

# Capabilities zeroed on the battery device at night (optional — battery may
# still be discharging, but if inverter is off these will all be 0 anyway)
_BATTERY_NIGHT_ZERO = frozenset({
    "measure_power.battery",
    "measure_power.battery_charging", "measure_power.battery_discharging",
    "measure_voltage.battery",
    "measure_current.battery",
})


def _to_int(val, default: int) -> int:
    if not val:
        return default
    try:
        return int(val)
    except (ValueError, TypeError):
        return default


# 3-phase hybrids have no usable grid status register (89 reads 0xFFFF on a
# SUN-20K-SG01HP3), but the grid voltages drop to 0 V at the first poll after a cut
# (issue #10). The gap between the two thresholds keeps a sagging grid from flapping.
_GRID_PHASE_VOLTAGES = ("Grid Voltage L1", "Grid Voltage L2", "Grid Voltage L3")
_GRID_LOST_V = 100.0      # all three phases below → lost
_GRID_BACK_V = 180.0      # any phase above → restored
_GRID_VOLTAGE_MODELS = frozenset({"deye_sg01hp3", "deye_sg04lp3"})  # tested on SG01HP3


def _grid_available_from(values: dict, was_available: bool,
                         use_voltage: bool = True) -> bool | None:
    """Grid up (True) / down (False) from one successful poll, None when the model
    reports neither a grid status nor three phase voltages. A failed poll never
    gets here, so a stale or missing read can't count as a cut."""
    status = values.get("Grid-connected Status") or values.get("Grid Connected Status")
    if status is not None:
        return str(status).lower() == "on-grid"
    volts = [values.get(k) for k in _GRID_PHASE_VOLTAGES]
    if not use_voltage or not all(isinstance(v, (int, float)) for v in volts):
        return None
    if all(v < _GRID_LOST_V for v in volts):
        return False
    if any(v > _GRID_BACK_V for v in volts):
        return True
    return was_available


_GRID_FLOW_MIN_W = 10.0   # above this, power is really flowing in or out


def _grid_flow(power: float, prev: str | None) -> str:
    """Grid direction from the meter power (+ = import): import, export or idle.
    A direction starts above 10 W and lasts until the power reaches zero or turns
    around, so a reading that wobbles near 10 W doesn't start it again and again."""
    if power > _GRID_FLOW_MIN_W or (power > 0 and prev == "import"):
        return "import"
    if power < -_GRID_FLOW_MIN_W or (power < 0 and prev == "export"):
        return "export"
    return "idle"


_INVERTER_PHASE_POWER = ("Inverter L1 Power", "Inverter L2 Power", "Inverter L3 Power")


def _with_phase_total(values: dict) -> dict:
    """3-phase hybrids: AC Output Power comes from register 636, the low word of a
    32-bit total that wraps above 32.7 kW (35-50 kW HV models). The three 16-bit phase
    powers don't, so their sum replaces it when all three are there. Copy — the dict
    is shared with the battery and grid meter devices of the same logger."""
    if "Inverter Power" not in values:
        return values
    phases = [values.get(k) for k in _INVERTER_PHASE_POWER]
    if not all(isinstance(p, (int, float)) for p in phases):
        return values
    return {**values, "Inverter Power": sum(phases)}


class DeyeDevice(Device):

    _sensor_cap_map: dict = {}
    _consecutive_errors: int = 0
    _last_power_w: float = 0.0
    _is_battery: bool = False
    _is_grid_meter: bool = False
    _was_producing: bool | None = None  # None = first poll, state not yet known
    _grid_was_available: bool = True
    _is_unavailable: bool = False
    _notification_sent: bool = False  # offline notification already sent this outage
    _prev_charging_state: str | None = None   # battery: last known charging state
    _prev_grid_flow: str | None = None        # grid meter: import / export / idle
    _had_fault: bool | None = None            # None = first poll, state not yet known
    _sun_cache: tuple | None = None   # (cache_date, sunrise_utc, sunset_utc)
    _was_night: bool = False          # last poll's night/day state, for transition logging
    _daily_date: str | None = None    # Homey-local ISO date the daily counters belong to
    _daily_stale: bool = False        # after a midnight reset: inverter still reports yesterday's
    _month: MonthEnergy | None = None  # energy of the current month (Solar Summary widget)
    _tz_error_logged: bool = False
    _tz_source: str | None = None     # how the local date was last worked out (logged on change)
    _last_heartbeat_at: float = 0.0   # monotonic time of the last routine "poll ok" log line
    _last_values: dict | None = None  # last successful poll — used by restore_capabilities
    _debug_off_task: asyncio.Task | None = None


    def _heartbeat_due(self) -> bool:
        """Throttle routine (non-transition) log lines to _HEARTBEAT_INTERVAL_S apart."""
        if debug.active(str(self._safe_int("loggerSerial", 0))):
            return True
        now = time.monotonic()
        if now - self._last_heartbeat_at >= _HEARTBEAT_INTERVAL_S:
            self._last_heartbeat_at = now
            return True
        return False

    # ── Lifecycle ─────────────────────────────────────────────────────────────

    async def on_init(self) -> None:
        device_type = self.get_setting("device_type") or "inverter"
        self._is_battery    = (device_type == "battery")
        self._is_grid_meter = (device_type == "grid_meter")
        host = self.get_setting("host") or ""
        self.log(f"DeyeDevice init — type={device_type} host={host}")

        # Homey Energy requires the inverter/solar producer to be a solarpanel
        # device. Older paired devices inherited the generic driver class
        # ("other"), which makes Solar disappear from the Energy Dashboard.
        if not self._is_battery and not self._is_grid_meter:
            try:
                if self.get_class() != "solarpanel":
                    await self.set_class("solarpanel")
                    self.log("Updated inverter device class to solarpanel")
            except Exception as e:
                _LOGGER.warning(f"Could not update inverter class to solarpanel: {e}")

        self._build_sensor_map()

        # Grid meters paired before v1.3.2 don't have measure_power — add it now.
        # Required for measurePowerConsumedCapability (live grid W in Homey Energy Dashboard).
        if (self._is_grid_meter
                and self.has_capability("measure_power.grid")
                and not self.has_capability("measure_power")):
            try:
                await self.add_capability("measure_power")
                self.log("Added measure_power cap to grid meter (upgraded from pre-1.3.2)")
            except Exception as e:
                _LOGGER.warning(f"Could not add measure_power to grid meter: {e}")

        # deye_string devices paired before fault_description was extended to
        # string models (register 101-106 confirmed by Deye's official Modbus
        # V118 doc) don't have the capability — add it now, no re-pairing needed.
        if (not self._is_battery and not self._is_grid_meter
                and self.get_setting("model") == "deye_string"
                and not self.has_capability("fault_description")):
            try:
                await self.add_capability("fault_description")
                self.log("Added fault_description cap to deye_string (Alert register confirmed)")
            except Exception as e:
                _LOGGER.warning(f"Could not add fault_description to deye_string: {e}")

        await self._ensure_pv_structural_caps()
        await self._ensure_battery_split_caps()
        await self._retitle_house_caps()
        await self._ensure_restore_button()
        await self._sync_battery_legacy_cap()
        # Init only enforces "hidden": re-adding on every start brought back unwired
        # PV3/PV4 inputs that pairing had filtered out. Adding happens when the user
        # turns a setting on (on_settings).
        await self._sync_detail_caps("showPvDetail", PV_DETAIL_CAPS, allow_add=False)
        await self._sync_detail_caps("showAcDetail", AC_DETAIL_CAPS, allow_add=False)

        # Initialise synthetic inverter caps to 0 so Energy Dashboard never shows null
        # before the first successful poll.
        if not self._is_battery and not self._is_grid_meter:
            for cap in ("measure_power.solar", "measure_power.load", "measure_power"):
                if self.has_capability(cap):
                    try:
                        await self._set(cap, 0)
                    except Exception:
                        pass

        self._attach_poller()
        if not self._is_battery:
            asyncio.create_task(self._refresh_wifi_info(host))
        if self.get_setting("debugLog"):
            await self._set_debug_logging(True)

    async def on_settings(self, old_settings=None, new_settings=None, changed_keys=None) -> None:
        # Homey Python SDK passes changed_keys as a keyword argument list.
        # Guard against None in case the SDK calls with no changedKeys.
        keys = changed_keys or []
        new = new_settings or {}
        changed = {k: new.get(k) for k in _CONNECTION_KEYS if k in keys}
        if changed:
            await self.apply_connection_settings(changed)
        elif any(k in keys for k in ("solar_latitude", "solar_longitude")):
            self._sun_cache = None

        if "showPvDetail" in keys:
            await self._sync_detail_caps("showPvDetail", PV_DETAIL_CAPS, (new_settings or {}).get("showPvDetail"))
        if "showAcDetail" in keys:
            await self._sync_detail_caps("showAcDetail", AC_DETAIL_CAPS, (new_settings or {}).get("showAcDetail"))
        if "debugLog" in keys:
            await self._set_debug_logging(bool((new_settings or {}).get("debugLog")))
        if "showBatterySigned" in keys:
            await self._sync_battery_legacy_cap((new_settings or {}).get("showBatterySigned"))

    async def apply_connection_settings(self, changed: dict) -> None:
        """Re-attach the poller with the new connection values and copy them to the
        other devices of the same logger.

        `changed` holds the new values explicitly: inside on_settings get_setting()
        still returns the old ones, and set_settings() from code (repair, siblings)
        never triggers on_settings. Without the sibling copy, the device that
        initialises last after a restart would re-point the shared poller at its
        stale host/model and take every device of the logger offline.
        """
        old_serial = self._safe_int("loggerSerial", 0)
        self._detach_poller()
        self._build_sensor_map(changed.get("model"))
        self._attach_poller(changed)

        if "host" in changed and not self._is_battery:
            asyncio.create_task(self._refresh_wifi_info(changed["host"] or ""))

        for dev in self.driver.get_devices():
            if dev is self or dev._safe_int("loggerSerial", 0) != old_serial:
                continue
            try:
                await dev.set_settings(changed)
                if "model" in changed:
                    dev._build_sensor_map(changed["model"])
                if "loggerSerial" in changed:
                    dev._detach_poller()
                    dev._attach_poller(changed)
            except Exception as e:
                _LOGGER.warning(f"Sync connection settings to sibling device failed: {e}")

    async def _ensure_battery_split_caps(self) -> None:
        """Battery device: add the never-negative Charge/Discharge Power pair and
        relabel the two signed values (community issue #3, 1.4.13). Nothing is
        removed and no value changes meaning, so existing Flows keep working.

        Runs once per device (store flag) — setCapabilityOptions is expensive.
        Hiding measure_power (uiComponent None) is attempted but may not be
        honoured at runtime on already-paired devices; it is then just shown
        with its explicit "(Homey Energy)" title.
        """
        if not self._is_battery or not self.has_capability("measure_power"):
            return
        # Derived from Battery Power in _on_values; SOFAR maps have no status register,
        # so SOFAR battery devices paired in 1.4.12 lack it (needed by the Flow triggers).
        if not self.has_capability("battery_charging_state"):
            try:
                await self.add_capability("battery_charging_state")
                await self.set_capability_options(
                    "battery_charging_state", {"title": capability_title("Battery Status")})
                self.log("Added battery_charging_state")
            except Exception as e:
                _LOGGER.warning(f"Add battery_charging_state failed: {e}")
        if (self.get_store() or {}).get("battery_split_v") == 1:
            return
        for cap_id, title in BATTERY_SPLIT_CAP_TITLES.items():
            try:
                if not self.has_capability(cap_id):
                    await self.add_capability(cap_id)
                    self.log(f"Added battery capability {cap_id}")
                await self.set_capability_options(cap_id, {"title": capability_title(title)})
            except Exception as e:
                _LOGGER.warning(f"Add battery capability {cap_id} failed: {e}")
        try:
            await self.set_capability_options("measure_power", {
                "title": capability_title(BATTERY_ENERGY_TITLE),
                "uiComponent": None,
            })
        except Exception as e:
            _LOGGER.warning(f"Hide measure_power failed ({e}) — retrying with title only")
            try:
                await self.set_capability_options(
                    "measure_power", {"title": capability_title(BATTERY_ENERGY_TITLE)})
            except Exception as e2:
                _LOGGER.warning(f"Set measure_power title failed: {e2}")
        if self.has_capability(BATTERY_LEGACY_CAP):
            try:
                await self.set_capability_options(
                    BATTERY_LEGACY_CAP, {"title": capability_title(BATTERY_LEGACY_TITLE)})
            except Exception as e:
                _LOGGER.warning(f"Set {BATTERY_LEGACY_CAP} title failed: {e}")
        try:
            await self.set_store_value("battery_split_v", 1)
        except Exception as e:
            _LOGGER.warning(f"Store battery_split_v failed: {e}")

    async def _ensure_restore_button(self) -> None:
        """Maintenance action (device settings → Maintenance) that re-adds missing
        capabilities without re-pairing. Its options (maintenanceAction, title)
        come from driver.compose.json capabilitiesOptions."""
        try:
            if not self.has_capability(RESTORE_BUTTON_CAP):
                await self.add_capability(RESTORE_BUTTON_CAP)
            self.register_capability_listener(RESTORE_BUTTON_CAP, self._on_restore_button)
        except Exception as e:
            _LOGGER.warning(f"Restore button setup failed: {e}")
        if self._is_battery or self._is_grid_meter or self.get_setting("model") != "deye_string":
            return
        try:
            if not self.has_capability(REMOVE_CT_BUTTON_CAP):
                await self.add_capability(REMOVE_CT_BUTTON_CAP)
            self.register_capability_listener(REMOVE_CT_BUTTON_CAP, self._on_remove_ct_button)
        except Exception as e:
            _LOGGER.warning(f"Remove-CT button setup failed: {e}")

    async def _on_remove_ct_button(self, value, **kwargs) -> None:
        """String inverter without a CT: drop the meter values that can only read 0.
        Explicit user action — Flows using these capabilities stop working."""
        removed = []
        pv_caps = {f"measure_{q}.pv{n}" for q in ("voltage", "current", "power") for n in (3, 4)}
        unused_pv = {c for c in pv_caps if self.has_capability(c) and self._pv_input_unused(c)}
        # Radiator sensor absent on many units: register reads 0 → (0-1000)*0.1 = -100 °C,
        # dropped by the definition's validation. Only judged when the same poll
        # delivered the DC temperature, so a failed or partial poll removes nothing.
        values = self._last_values or {}
        sensor = {c: n for n, c in self._sensor_cap_map.items()}
        rad = "measure_temperature.radiator"
        rad_missing = (sensor.get("measure_temperature") in values
                       and float(values.get(sensor.get(rad), -100) or -100) < -50)
        extra = {rad} if self.has_capability(rad) and rad_missing else set()
        for cap in sorted(STRING_CT_CAPS | unused_pv | extra):
            if self.has_capability(cap):
                try:
                    await self.remove_capability(cap)
                    removed.append(cap)
                except Exception as e:
                    _LOGGER.warning(f"Remove {cap} failed: {e}")
        self.log(f"Remove unused values: removed {removed or 'nothing'}")

    async def _retitle_house_caps(self) -> None:
        """Inverter device: apply the 1.4.14 house-consumption titles to devices
        paired earlier (capability titles are fixed at pairing). Labels only —
        IDs and values are unchanged, so Flows are unaffected. Runs once."""
        if self._is_battery or self._is_grid_meter:
            return
        if (self.get_store() or {}).get("house_titles_v") == 1:
            return
        for cap_id, title in HOUSE_CAP_TITLES.items():
            if not self.has_capability(cap_id):
                continue
            try:
                await self.set_capability_options(cap_id, {"title": capability_title(title)})
            except Exception as e:
                _LOGGER.warning(f"Retitle {cap_id} failed: {e}")
        try:
            await self.set_store_value("house_titles_v", 1)
        except Exception as e:
            _LOGGER.warning(f"Store house_titles_v failed: {e}")

    async def _sync_battery_legacy_cap(self, value=_UNSET) -> None:
        """Battery device: show/hide the legacy signed measure_power.battery
        (+ = discharging) per the showBatterySigned setting. Same None → "show"
        rule as _sync_detail_caps: devices paired before the setting existed
        keep the capability their Flows may depend on. New pairings store False.
        """
        if not self._is_battery or not self.has_capability("measure_power"):
            return
        raw = self.get_setting("showBatterySigned") if value is _UNSET else value
        show = True if raw is None else bool(raw)
        has_it = self.has_capability(BATTERY_LEGACY_CAP)
        try:
            if show and not has_it:
                await self.add_capability(BATTERY_LEGACY_CAP)
                await self.set_capability_options(
                    BATTERY_LEGACY_CAP, {"title": capability_title(BATTERY_LEGACY_TITLE)})
                self.log(f"Added {BATTERY_LEGACY_CAP} (showBatterySigned)")
            elif not show and has_it:
                await self.remove_capability(BATTERY_LEGACY_CAP)
                self.log(f"Removed {BATTERY_LEGACY_CAP} (showBatterySigned)")
        except Exception as e:
            _LOGGER.warning(f"Sync {BATTERY_LEGACY_CAP} failed: {e}")

    async def _sync_detail_caps(self, setting_id: str, cap_group: frozenset, value=_UNSET,
                                allow_add: bool = True) -> None:
        """Add/remove a group of optional detail capabilities to match a device
        setting — no re-pairing needed. Inverter device only: PV string and AC
        connection detail don't apply to the battery or grid-meter device.

        Only acts on capabilities this model actually has a sensor for
        (intersected with _sensor_cap_map) — never adds a capability with no
        real register behind it.

        `value`, when given, is used as-is (the fresh value from on_settings'
        new_settings — self.get_setting() can still return the *previous*
        value at the moment on_settings fires, since Homey calls this hook
        before persisting the change; reading it here inverted the toggle).
        When omitted (on_init, no settings-change event to read from),
        falls back to self.get_setting().
        """
        if self._is_battery or self._is_grid_meter:
            return
        raw = self.get_setting(setting_id) if value is _UNSET else value
        # Devices paired before this setting existed have no stored value for
        # it — get_setting() returns None. Treat that as "show" (matches the
        # driver.compose.json default of true), not "hide": these capabilities
        # must never disappear from an existing device unless the user
        # explicitly unchecks the setting themselves.
        show = True if raw is None else bool(raw)
        relevant = cap_group & set(self._sensor_cap_map.values())
        for cap in relevant:
            try:
                if show and not self.has_capability(cap):
                    if not allow_add or self._pv_input_unused(cap):
                        continue
                    await self.add_capability(cap)
                    # addCapability() falls back to the capability's generic
                    # built-in title (e.g. every measure_voltage.* tile just
                    # says "Voltage") — restore the specific one pairing would
                    # have set (e.g. "PV1 Voltage").
                    title_key = DETAIL_CAP_TITLES.get(cap)
                    if title_key:
                        try:
                            await self.set_capability_options(cap, {"title": capability_title(title_key)})
                        except Exception as e:
                            _LOGGER.warning(f"Set title for {cap} failed: {e}")
                    self.log(f"Added detail capability {cap} ({setting_id})")
                elif not show and self.has_capability(cap):
                    await self.remove_capability(cap)
                    self.log(f"Removed detail capability {cap} ({setting_id})")
            except Exception as e:
                _LOGGER.warning(f"Sync detail capability {cap} ({setting_id}) failed: {e}")

    def _pv_input_unused(self, cap: str) -> bool:
        """True for a PV3/PV4 capability whose input read 0 V in the last poll while
        PV1 or PV2 had voltage (daytime, so the reading means "not wired").
        Without such a poll nothing is considered unused."""
        m = re.search(r"\.pv([34])$", cap)
        if not m:
            return False
        values = self._last_values or {}

        def volts(n: int) -> float:
            name = next((s for s, c in self._sensor_cap_map.items() if c == f"measure_voltage.pv{n}"), None)
            return float(values.get(name) or 0) if name else 0.0

        return (volts(1) > 10 or volts(2) > 10) and volts(int(m.group(1))) <= 1

    async def restore_capabilities(self) -> list[str]:
        """Re-add every capability pairing would create for this device (with
        all advanced sensors), on the same device — same ID, Flows and Insights
        intact. Add only, never removes. Triggered by the "Restore capabilities"
        maintenance button and by the repair screen.

        Uses the poller's last values for the PV3/PV4 "is it wired?" filter
        (no extra connection to the logger, which handles concurrent clients
        poorly); without values, PV3/PV4 are only kept if already present.
        Respects the showPvDetail / showAcDetail / showBatterySigned settings.
        Returns the IDs of the capabilities that were added.
        """
        from app.drivers.deye.driver import plan_device_capabilities

        model = self.get_setting("model") or "deye_string"
        dtype = "battery" if self._is_battery else "grid_meter" if self._is_grid_meter else "inverter"
        values = dict(self._last_values or {})
        # deye_string: load/grid/energy and radiator sensors need a CT meter or don't
        # exist on most units (0 W, or "consumption" mirroring production). Pairing
        # only adds them via explicit opt-in boxes, and restore can't remove — so
        # restore the default set there.
        plan = plan_device_capabilities(model, values, advanced=(model != "deye_string")).get(dtype)
        if not plan:
            self.log(f"Restore capabilities: nothing planned for {dtype} ({model})")
            return []

        hidden: set[str] = set()
        if self.get_setting("showPvDetail") is False:
            hidden |= PV_DETAIL_CAPS
        if self.get_setting("showAcDetail") is False:
            hidden |= AC_DETAIL_CAPS

        added: list[str] = []
        for cap in plan["caps"]:
            if self.has_capability(cap) or cap in hidden:
                continue
            if not values and (".pv3" in cap or ".pv4" in cap):
                continue
            opts = {k: v for k, v in plan["opts"].get(cap, {}).items() if k in ("title", "uiComponent")}
            try:
                await self.add_capability(cap)
                added.append(cap)
            except Exception as e:
                _LOGGER.warning(f"Restore: add {cap} failed: {e}")
                continue
            if opts:
                try:
                    await self.set_capability_options(cap, opts)
                except Exception as e:
                    _LOGGER.warning(f"Restore: set options for {cap} failed ({e}) — title only")
                    if "title" in opts:
                        try:
                            await self.set_capability_options(cap, {"title": opts["title"]})
                        except Exception as e2:
                            _LOGGER.warning(f"Restore: set title for {cap} failed: {e2}")

        await self._sync_battery_legacy_cap()
        self.log(f"Restore capabilities ({dtype}, {model}): added {added or 'nothing'}")
        return added

    async def _on_restore_button(self, value, **kwargs) -> None:
        await self.restore_capabilities()

    async def on_deleted(self) -> None:
        self._detach_poller()
        if self.get_setting("debugLog"):
            await self._set_debug_logging(False)

    async def _set_debug_logging(self, on: bool) -> None:
        """'Debug logging' device setting: detailed lines for this device's logger in
        a remote user's diagnostic report. Auto-off after _DEBUG_SETTING_MAX_S — the
        report keeps only ~100 lines, and a forgotten debug flood would push the real
        history out. Keyed by logger serial: the inverter, battery and meter of one
        logger share its polls."""
        if self._debug_off_task and not self._debug_off_task.done():
            self._debug_off_task.cancel()
        self._debug_off_task = None
        debug.set_enabled(str(self._safe_int("loggerSerial", 0)), on)
        if on:
            self._debug_off_task = asyncio.create_task(self._debug_auto_off())
        self.log(f"Debug logging {'on — switches off in ' + str(_DEBUG_SETTING_MAX_S // 60) + ' min' if on else 'off'}")

    async def _debug_auto_off(self) -> None:
        try:
            await asyncio.sleep(_DEBUG_SETTING_MAX_S)
        except asyncio.CancelledError:
            return
        self._debug_off_task = None  # don't cancel ourselves in _set_debug_logging
        try:
            await self.set_settings({"debugLog": False})
        except Exception as e:
            _LOGGER.warning(f"Debug logging auto-off: could not clear the setting: {e}")
        await self._set_debug_logging(False)

    def _safe_int(self, key: str, default: int) -> int:
        return _to_int(self.get_setting(key), default)

    # ── Sensor map ────────────────────────────────────────────────────────────

    def _build_sensor_map(self, model: str | None = None) -> None:
        import json
        model = model or self.get_setting("model") or "deye_string"
        defs_dir = os.path.join(os.path.dirname(__file__), "..", "..", "inverter_definitions")
        json_path = os.path.join(defs_dir, f"{model}.json")
        try:
            with open(json_path, encoding="utf-8") as f:
                definition = json.load(f)
            sensors = [item
                       for group in definition.get("parameters", [])
                       for item in group.get("items", [])]
            raw_map = get_sensor_capability_map(sensors)

            # Filter and remap by device type so each device only processes its own caps
            if self._is_grid_meter:
                self._sensor_cap_map = {
                    sensor: GRID_CAP_REMAP.get(cap, cap)
                    for sensor, cap in raw_map.items()
                    if cap in GRID_METER_CAPS
                }
            elif self._is_battery:
                self._sensor_cap_map = {
                    sensor: cap for sensor, cap in raw_map.items()
                    if cap in BATTERY_CAPS
                }
            else:
                # Hybrid models: exclude GRID_METER_CAPS (they live on the grid meter device).
                # String/micro inverters: keep grid caps on the main inverter tile (no grid device).
                is_hybrid = model in HYBRID_MODELS
                self._sensor_cap_map = {
                    sensor: cap for sensor, cap in raw_map.items()
                    if cap not in BATTERY_CAPS and (not is_hybrid or cap not in GRID_METER_CAPS)
                }

            self.log(f"Sensor map: {len(self._sensor_cap_map)} sensors, model={model}")
        except Exception as e:
            _LOGGER.error(f"Failed to build sensor map: {e}")
            self._sensor_cap_map = {}

    async def _ensure_pv_structural_caps(self) -> None:
        """Add missing PV1/PV2 Power capabilities to inverter devices paired during weak sunlight.

        The pairing sensor filter used to exclude PV1/PV2 sensors when they read 0 at
        detection time (e.g. sunset or cloudy startup). The bug affected all models except
        deye_string. This method runs once at startup and silently adds any missing
        PV1/PV2 Power caps so existing devices recover without requiring re-pairing.

        Only Power — never Voltage/Current. Those are governed entirely by the
        showPvDetail device setting (_sync_detail_caps, called right after this),
        which must be free to remove them; force-adding them here on every
        init would fight that setting. Power derivation for string/micro
        (V×I at poll time) reads raw register values via _sensor_cap_map, not
        through the Voltage/Current Homey capabilities, so it's unaffected
        either way.
        """
        if self._is_battery:
            # Battery structural caps: meter_power.battery_discharged was missing on devices
            # paired before the capability_map fix (total.+charg incorrectly matched "discharge").
            if not self.has_capability("meter_power.battery_discharged"):
                try:
                    await self.add_capability("meter_power.battery_discharged")
                    self.log("Added missing battery_discharged cap (recovered from cap_map bug)")
                except Exception as e:
                    _LOGGER.warning(f"Could not add meter_power.battery_discharged: {e}")
            return
        if self._is_grid_meter:
            return
        model = (self.get_setting("model") or "").strip()
        if not model:
            return

        if model in HYBRID_MODELS or model in _DERIVED_PV_POWER_MODELS:
            # measure_power.solar is the Energy Dashboard production source.
            # Without it, the pairing-time measurePowerProducedCapability falls back to measure_power (AC output).
            required = ("measure_power.pv1", "measure_power.pv2", "measure_power.solar")
        else:
            return

        for cap_id in required:
            if self.has_capability(cap_id):
                continue
            try:
                await self.add_capability(cap_id)
                self.log(f"Added missing PV structural cap {cap_id} ({model})")
            except Exception as e:
                _LOGGER.warning(f"Could not add missing PV cap {cap_id}: {e}")

    # ── SharedPoller ──────────────────────────────────────────────────────────

    def _poller_cfg(self, new: dict | None = None) -> dict:
        new = new or {}
        def num(key: str, default: int) -> int:
            return _to_int(new[key], default) if key in new else self._safe_int(key, default)
        return {
            "host":     (new["host"] if "host" in new else self.get_setting("host")) or "",
            "port":     num("port", 8899),
            "slave_id": num("slaveId", 1),
            "model":    (new["model"] if "model" in new else self.get_setting("model")) or "deye_string",
            "interval": max(35, num("pollingInterval", 60)),
        }

    def _attach_poller(self, new: dict | None = None) -> None:
        new = new or {}
        serial = _to_int(new["loggerSerial"], 0) if "loggerSerial" in new else self._safe_int("loggerSerial", 0)
        poller = _poller_mod.get_or_create(serial, **self._poller_cfg(new))
        poller.units.restore((self.get_store() or {}).get("coarseUnits"))
        self._units = poller.units
        poller.subscribe(self._on_values)
        self.log(f"Subscribed to SharedPoller serial={serial}")

    def _detach_poller(self) -> None:
        _poller_mod.release_callback(self._on_values)

    async def _store_units(self) -> None:
        """Remember 10x units (lib/hybrid_units.py) so a restart reads them right from
        the first poll — at night the readings may be too small to tell again."""
        units = getattr(self, "_units", None)
        if units is None:
            return
        coarse = sorted(units.coarse)
        if coarse != sorted((self.get_store() or {}).get("coarseUnits") or []):
            await self.set_store_value("coarseUnits", coarse)
            self.log(f"inverter reports in 10x units: {', '.join(coarse) or 'none'}")

    # ── Value handler ─────────────────────────────────────────────────────────

    def _is_string_night(self) -> bool:
        """True when this is a string/micro inverter device during night hours.
        Convenience wrapper — computes sun_times internally."""
        return self._is_string_night_from(self._get_sunrise_sunset())

    def _is_string_night_from(self, sun_times: tuple[float, float, str] | None,
                              margin: float = 0.5) -> bool:
        """True when this is a string/micro inverter device during night hours.
        Accepts pre-computed sun_times to avoid a second SDK call."""
        if self._is_battery or self._is_grid_meter:
            return False
        model = str(self.get_setting("model") or "")
        is_hybrid = model in HYBRID_MODELS
        return not is_hybrid and self._is_night_time_from(sun_times, margin)

    async def _enter_night(self, values: dict | None, sun_times) -> None:
        """String/micro night: zero the tiles once and treat failures as expected.
        `values` is None when the logger has already lost power (not an error)."""
        self._consecutive_errors = 0
        await self._clear_warning()
        if self._is_unavailable:
            self._is_unavailable = False
            await self.set_available()
        if not self._was_night:  # once per night (and after an app restart at night)
            await self._apply_zeros()
        # Close the production day: the last daytime poll may still have been above
        # the 5 W threshold, or the logger lost power first — then "Solar production
        # stopped" and the daily summary would never fire that day. No-op if already
        # stopped (or first poll after startup).
        try:
            await self._fire_production_triggers(values or self._last_values or {}, 0.0)
        except Exception as e:
            _LOGGER.warning(f"Production-stopped trigger at night entry failed: {e}")
        # Log immediately on entering night (transition) or every _HEARTBEAT_INTERVAL_S
        # while it persists — a line per poll would burn through the ~100-line
        # diagnostic report window in a few hours.
        if not self._was_night or self._heartbeat_due():
            if values is None:
                self.log("night offline (expected) — logger without power")
            elif sun_times:
                sr, ss = sun_times
                self.log(f"night offline (expected) "
                         f"| sunrise≈{sr:.2f}h sunset≈{ss:.2f}h (UTC)")
            else:
                self.log("night offline (expected)")
        self._was_night = True

    async def _local_date(self) -> str | None:
        """Homey-local calendar date (ISO) — see lib/local_time.py for why the SDK's
        time zone can't be trusted alone. None when it can't be worked out."""
        try:
            homey_tz = self.homey.clock.get_timezone()
            learned = (self.get_store() or {}).get("homeyTimezone")
            if real_tz_name(homey_tz) and homey_tz != learned:
                try:  # only a hint for later starts — today's date doesn't depend on it
                    await self.set_store_value("homeyTimezone", homey_tz)
                except Exception:
                    pass
            tz, how = resolve_tz(homey_tz, learned, self._longitude())
            if how != self._tz_source:
                self._tz_source = how
                self.log(f"daily reset uses {how}")
            return local_date(tz)
        except Exception as e:
            if not self._tz_error_logged:  # once — otherwise the reset silently never happens
                self._tz_error_logged = True
                self.log(f"daily reset unavailable — local date not available: {e}")
            return None

    def _longitude(self) -> float | None:
        """Same source as the sun times: the manual setting, else Homey's location."""
        lng = self._get_float_setting("solar_longitude")
        if lng:
            return lng
        try:
            return self.homey.geolocation.get_longitude()
        except Exception:
            return None

    async def _maybe_reset_daily(self) -> None:
        """Reset daily energy at midnight setting (string/micro inverters): zero the
        daily counters at Homey-local midnight — not UTC — and hold them at 0 until
        production starts, ignoring the inverter's (yesterday's) values meanwhile.
        Runs on every poll, also while the logger is offline at night. Date and hold
        live in the device store too, so an app restart before dawn keeps both."""
        if (self._is_battery or self._is_grid_meter
                or self.get_setting("model") in HYBRID_MODELS):
            return  # hybrids stay on all night and reset on their own clock
        # Devices paired before this setting existed return None: default on.
        if self.get_setting("resetDailyMidnight") is False:
            if self._daily_stale:
                await self._set_daily_stale(False)
            return
        today = await self._local_date()
        if today is None:
            return
        if self._daily_date is None:  # app start: resume from the store
            store = self.get_store() or {}
            self._daily_date = store.get("dailyLocalDate")
            self._daily_stale = bool(store.get("dailyStale"))
            if self._daily_date is None:  # first run: today's values are the inverter's
                self._daily_date = today
                await self._store_daily()
                return
        if today == self._daily_date:
            return
        self._daily_date = today
        await self._set_daily_stale(True)
        for cap in _DAILY_CAPS:
            if self.has_capability(cap):
                await self._set(cap, 0)
        self.log(f"daily energy reset at local midnight, {self._tz_source} — waiting for production")

    async def _update_month(self) -> None:
        """Keep the lifetime at the start of the month, for the Solar Summary widget."""
        if self._month is None:
            self._month = MonthEnergy((self.get_store() or {}).get("energyMonth"))

        def value(cap: str):
            return self.get_capability_value(cap) if self.has_capability(cap) else None

        if self._month.update(await self._local_date(), value("meter_power"), value("meter_power.today")):
            await self.set_store_value("energyMonth", self._month.as_dict())

    def month_energy(self) -> tuple[float | None, float | None]:
        """kWh produced this month (in the first month: since the first run) and last month."""
        if self._month is None or not self.has_capability("meter_power"):
            return None, None
        return self._month.value(self.get_capability_value("meter_power")), self._month.previous

    async def _set_daily_stale(self, stale: bool) -> None:
        self._daily_stale = stale
        await self._store_daily()

    async def _store_daily(self) -> None:
        try:
            await self.set_store_value("dailyLocalDate", self._daily_date)
            await self.set_store_value("dailyStale", self._daily_stale)
        except Exception as e:
            _LOGGER.warning(f"Store daily reset state failed: {e}")

    async def _release_daily_hold(self, values: dict) -> None:
        """End the midnight hold once the panels produce: the inverter has zeroed (or
        is about to zero) its own daily counters by then."""
        if not self._daily_stale or self._last_power_w <= _PRODUCTION_STOP_W:
            return
        await self._set_daily_stale(False)
        for sensor_name, cap_id in self._sensor_cap_map.items():
            if cap_id in _DAILY_CAPS and self.has_capability(cap_id):
                value = values.get(sensor_name)
                if value is not None:
                    await self._set(cap_id, value)

    async def _on_values(self, values: dict | None, error: Exception | None = None) -> None:
        try:
            await self._maybe_reset_daily()
            if not self._is_battery and not self._is_grid_meter:
                await self._update_month()
        except Exception as e:
            _LOGGER.debug(f"Daily reset check failed: {e}")
        # Compute sun_times once — shared by both night checks below.
        sun_times = self._get_sunrise_sunset()

        if values is None:
            # For string/micro inverters: logger loses power at night — expected, not an
            # error. It's PV-powered, so it can drop out before sunset+30 min (cloud,
            # dusk) or come back after sunrise: within 1 h of either, an unreachable
            # logger also counts as night, so no daily "Connection failed" warning.
            if self._is_string_night_from(sun_times, margin=-1.0):
                await self._enter_night(None, sun_times)
                return
            await self._handle_error(error)
            return

        # Night mode — inverter only, and only for non-hybrid (hybrid stays on 24/7 via battery)
        if self._is_string_night_from(sun_times):
            await self._enter_night(values, sun_times)
            return

        # A transition (day resumed / recovered from failures) always forces the
        # upcoming heartbeat line through immediately, bypassing the throttle,
        # so the report shows fresh values right when something changed.
        force_heartbeat = self._was_night or self._consecutive_errors > 0
        if self._was_night:
            self.log("day resumed — polling normally")
            self._was_night = False
        if self._consecutive_errors > 0:
            self.log(f"poll recovered after {self._consecutive_errors} failed attempt(s) "
                     f"| first failure was: {self._first_error_reason}")
            self._first_error_reason = None
        self._consecutive_errors = 0
        await self._clear_warning()
        if self._notification_sent:
            self._notification_sent = False
            await self._notify_recovery()
        if self._is_unavailable:
            self._is_unavailable = False
            await self.set_available()

        values = _with_phase_total(values)
        self._last_values = values
        try:
            await self._store_units()
        except Exception as e:
            _LOGGER.debug(f"Storing units failed: {e}")

        for sensor_name, cap_id in self._sensor_cap_map.items():
            # sensor_cap_map is pre-filtered per device type in _build_sensor_map
            # has_capability guard below covers any edge cases
            value = values.get(sensor_name)
            if value is None:
                continue
            if not self.has_capability(cap_id):
                continue
            if self._daily_stale and cap_id in _DAILY_CAPS:
                continue  # yesterday's value — written once production starts below

            if cap_id == "alarm_generic":
                coerced = str(value).lower() in ("fault", "alarm", "warning")
            elif cap_id == "battery_charging_state":
                # For battery devices, the textual status register is less reliable than
                # deriving state from battery power. Skip it here and set it later.
                if self._is_battery:
                    continue
                v_lower = str(value).lower()
                if "discharge" in v_lower:
                    coerced = "discharge"
                elif "charge" in v_lower:
                    coerced = "charge"
                else:
                    coerced = "standby"
            else:
                coerced = value
                # Skip temperature readings below −50 °C: the Deye firmware returns
                # register value 0 for hardware sensors that are not physically present,
                # which yields (0 − 1000) × 0.1 = −100 °C.  Nothing legitimate runs
                # this cold, so we suppress the update rather than confuse Homey.
                if (cap_id.startswith("measure_temperature")
                        and isinstance(coerced, (int, float))
                        and coerced < -50):
                    continue

            await self._set(cap_id, coerced)

            if cap_id == "measure_power" and isinstance(value, (int, float)):
                self._last_power_w = float(value)

        # Each block below is independently guarded: a single malformed register
        # value (unexpected type from a bad JSON definition) must not abort the
        # remaining mirrors, flow triggers, or heartbeat log for this poll.
        if self._is_battery:
            try:
                # Derive battery_charging_state from Battery Power sign — more reliable than
                # the textual battery status register on hybrid models. Follow the more
                # conservative davidrapan HA convention: only switch state outside a +-50 W
                # deadband. Deye convention: positive Battery Power = discharging, negative = charging.
                if "Battery Power" in values and self.has_capability("battery_charging_state"):
                    raw_pwr = float(values.get("Battery Power") or 0)
                    if raw_pwr > 50:
                        await self._set("battery_charging_state", "discharge")
                    elif raw_pwr < -50:
                        await self._set("battery_charging_state", "charge")
                    else:
                        await self._set("battery_charging_state", "standby")

                # Mirror battery power to measure_power for the Energy Dashboard.
                # Deye: positive = discharging → negate for Homey convention (positive = charging).
                if "Battery Power" in values and self.has_capability("measure_power"):
                    raw = float(values.get("Battery Power") or 0)
                    await self._set("measure_power", -raw)
                    # Never-negative pair for the device card and Flows (issue #3).
                    if self.has_capability("measure_power.battery_charging"):
                        await self._set("measure_power.battery_charging", max(-raw, 0.0))
                    if self.has_capability("measure_power.battery_discharging"):
                        await self._set("measure_power.battery_discharging", max(raw, 0.0))
            except Exception as e:
                _LOGGER.debug(f"Battery mirror update failed: {e}")
            # Battery charging/discharging started — must run here: the shared
            # _fire_flow_triggers() below only runs for the inverter device.
            try:
                await self._fire_battery_triggers()
            except Exception as e:
                _LOGGER.debug(f"Battery flow trigger evaluation failed: {e}")
        elif self._is_grid_meter:
            try:
                # Mirror live grid power to base measure_power for measurePowerConsumedCapability.
                # Homey Energy reads measure_power to display instantaneous grid consumption (W).
                if self.has_capability("measure_power"):
                    grid_pwr = values.get("Total Grid Power")
                    if grid_pwr is not None:
                        await self._set("measure_power", float(grid_pwr))
            except Exception as e:
                _LOGGER.debug(f"Grid meter mirror update failed: {e}")
            # Grid export/import started — same reason as the battery triggers above.
            try:
                await self._fire_grid_meter_triggers()
            except Exception as e:
                _LOGGER.debug(f"Grid meter flow trigger evaluation failed: {e}")
        else:
            # Fault/alarm bit decoding — "Alert" exists on deye_hybrid,
            # deye_sg04lp3 and deye_string (see JSON definitions); absent on micro.
            if "Alert" in values and self.has_capability("fault_description"):
                try:
                    model = self.get_setting("model") or ""
                    await self._set("fault_description", _decode_alert(values.get("Alert"), model))
                except Exception as e:
                    _LOGGER.debug(f"Alert decode failed: {e}")

            try:
                # Inverter: ensure measure_power reflects solar production (not AC output,
                # which includes battery discharge and overstates production).
                if self.has_capability("measure_power.solar"):
                    pv_names = [n for n, c in self._sensor_cap_map.items()
                                if c.startswith("measure_power.pv")]
                    if pv_names:
                        # Multi-channel models (hybrid, sg04lp3): sum all individual PV channel powers.
                        # measure_power.solar is synthetic — no single sensor maps to it directly.
                        pv_total = sum(float(values.get(n) or 0) for n in pv_names)
                        await self._set("measure_power.solar", pv_total)
                        # Also write to measure_power so Homey Energy (class=solarpanel) reads
                        # solar production from the main capability — no measurePowerProducedCapability
                        # needed. Matches SMA/SigenEnergy pattern and restores 1.3.2 behaviour.
                        if self.has_capability("measure_power"):
                            await self._set("measure_power", pv_total)
                        self._last_power_w = pv_total
                    else:
                        # String models: measure_power.solar was already set by the "Input Power"
                        # sensor in the loop above (Input Power → measure_power.solar via cap map).
                        # measure_power (AC Output Power) keeps its sensor-loop value — do NOT
                        # override it with Input Power (DC). The Energy Dashboard reads solar
                        # production from measure_power.solar (measurePowerProducedCapability),
                        # so the AC Output Power tile stays accurate.
                        # Only update _last_power_w for solar flow triggers.
                        solar_sensor = next(
                            (sname for sname, cap in self._sensor_cap_map.items()
                             if cap == "measure_power.solar"),
                            None,
                        )
                        if solar_sensor is not None:
                            self._last_power_w = float(values.get(solar_sensor) or 0)
            except Exception as e:
                _LOGGER.debug(f"Solar mirror update failed: {e}")

            # ── Derived PV power for string / micro ────────────────────────
            # These models have no direct PV-power registers in the JSON definition.
            # Power is approximated as V × I per channel and written to the
            # measure_power.pv{N} capability (added at pairing / by _ensure_pv_structural_caps).
            # For deye_micro the derived total also drives measure_power.solar because
            # there is no "Input Power" register to use as a solar proxy.
            try:
                model = self.get_setting("model") or ""
                if model in _DERIVED_PV_POWER_MODELS:
                    derived_total = 0.0
                    for idx in (1, 2, 3, 4):
                        pwr_cap = f"measure_power.pv{idx}"
                        if not self.has_capability(pwr_cap):
                            continue
                        v_cap = f"measure_voltage.pv{idx}"
                        i_cap = f"measure_current.pv{idx}"
                        v_name = next(
                            (n for n, c in self._sensor_cap_map.items() if c == v_cap), None
                        )
                        i_name = next(
                            (n for n, c in self._sensor_cap_map.items() if c == i_cap), None
                        )
                        if v_name and i_name:
                            v_val = values.get(v_name)
                            i_val = values.get(i_name)
                            if v_val is not None and i_val is not None:
                                pv_power = round(float(v_val) * float(i_val), 1)
                                await self._set(pwr_cap, pv_power)
                                derived_total += pv_power

                    # deye_micro / deye_micro_2mppt: no "Input Power" register — use
                    # derived PV total as the solar proxy so the Energy Dashboard
                    # shows correct production.
                    if model in ("deye_micro", "deye_micro_2mppt") and self.has_capability("measure_power.solar"):
                        solar_w = round(derived_total, 1)
                        await self._set("measure_power.solar", solar_w)
                        if self.has_capability("measure_power"):
                            await self._set("measure_power", solar_w)
                        self._last_power_w = solar_w
            except Exception as e:
                _LOGGER.debug(f"Derived PV power update failed: {e}")

            # After a midnight reset the inverter keeps reporting yesterday's daily
            # totals until it zeroes them itself, shortly after it wakes up (seen:
            # 0 W with 45.5 kWh at 07:57, 0.0 kWh at 08:03 with 84 W).
            try:
                await self._release_daily_hold(values)
            except Exception as e:
                _LOGGER.debug(f"Daily caps update failed: {e}")

            # ── Flow triggers ──────────────────────────────────────────────
            try:
                await self._fire_flow_triggers(values)
            except Exception as e:
                _LOGGER.debug(f"Flow trigger evaluation failed: {e}")

        # ── Poll heartbeat ──────────────────────────────────────────────────
        # Throttled to _HEARTBEAT_INTERVAL_S — logging this on every single poll
        # (every 35-60 s) would fill the ~100-line diagnostic report window with
        # routine "poll ok" noise in under 2 hours. force_heartbeat bypasses the
        # throttle right after a transition so the report shows it happened.
        if force_heartbeat or self._heartbeat_due():
            try:
                if self._is_battery:
                    raw_pwr = float(values.get("Battery Power") or 0)
                    soc = values.get("Battery SOC") or 0
                    state = ("discharge" if raw_pwr > 50
                             else "charge" if raw_pwr < -50
                             else "standby")
                    self.log(f"poll ok | battery={raw_pwr:+.0f}W({state}) SOC={soc}%")
                elif self._is_grid_meter:
                    grid = values.get("Total Grid Power") or 0
                    self.log(f"poll ok | grid={float(grid):+.0f}W")
                else:
                    solar = self._last_power_w or 0
                    daily = 0 if self._daily_stale else (
                        values.get("Today Production") or values.get("Daily Production") or 0)
                    self.log(f"poll ok | solar={solar:.0f}W daily={float(daily):.1f}kWh")
            except Exception as e:
                _LOGGER.debug(f"Poll heartbeat log failed: {e}")

    async def _fire_flow_triggers(self, values: dict) -> None:
        """Fire flow triggers based on state transitions detected in poll values."""
        power = float(self._last_power_w or 0)
        await self._fire_fault_trigger()
        await self._fire_production_triggers(values, power)
        await self._fire_grid_connection_triggers(values)
        await self._fire_battery_triggers()
        await self._fire_grid_meter_triggers()
        await self._fire_data_updated_trigger(values, power)

    async def _fire_fault_trigger(self) -> None:
        """Fault/alarm detected — edge-triggered, only on the OK → fault transition
        (fault_description was already updated earlier in _on_values for this poll)."""
        if not self.has_capability("fault_description"):
            return
        description = self.get_capability_value("fault_description") or "OK"
        has_fault = description != "OK"
        if self._had_fault is None:
            self._had_fault = has_fault
        elif has_fault and not self._had_fault:
            self._had_fault = True
            await self._trigger("fault_detected", {"description": description})
        elif not has_fault and self._had_fault:
            self._had_fault = False

    async def _fire_production_triggers(self, values: dict, power: float) -> None:
        """Solar production started / stopped, plus the end-of-day daily summary."""
        threshold = _PRODUCTION_STOP_W if self._was_producing else _PRODUCTION_START_W
        is_producing = power > threshold
        if self._was_producing is None:
            # First poll after startup — record state silently, no transition to fire.
            self._was_producing = is_producing
        elif is_producing and not self._was_producing:
            self._was_producing = True
            self.log(f"production started — {power:.0f}W")
            await self._trigger("solar_production_started", {"power": power})
        elif not is_producing and self._was_producing:
            self._was_producing = False
            await self._trigger("solar_production_stopped", {})
            # Daily data updated — fires once at end of day when production stops.
            # sell/buy are 0 on string inverters (no CT clamp); populated on hybrid.
            daily_tokens = {
                "daily_production": 0.0,
                "daily_consumption": 0.0,
                "daily_sell": 0.0,
                "daily_buy": 0.0,
            }
            for sname, cap in self._sensor_cap_map.items():
                v = values.get(sname)
                if v is None:
                    continue
                if cap == "meter_power.today":
                    daily_tokens["daily_production"] = float(v)
                elif cap == "meter_power.today_load":
                    daily_tokens["daily_consumption"] = float(v)
                elif cap == "meter_power.today_export":
                    daily_tokens["daily_sell"] = float(v)
                elif cap == "meter_power.today_import":
                    daily_tokens["daily_buy"] = float(v)
            self.log(f"production stopped — daily {daily_tokens['daily_production']:.2f}kWh")
            await self._trigger("daily_data_updated", daily_tokens)

    async def _fire_grid_connection_triggers(self, values: dict) -> None:
        """Grid lost / restored (hybrids, inverter device only)."""
        if self._is_battery or self._is_grid_meter:
            return
        grid_available = _grid_available_from(
            values, self._grid_was_available,
            use_voltage=self.get_setting("model") in _GRID_VOLTAGE_MODELS)
        if grid_available is None:
            return
        volts = "/".join(f"{values[k]:.0f}" for k in _GRID_PHASE_VOLTAGES
                         if isinstance(values.get(k), (int, float)))
        if not grid_available and self._grid_was_available:
            self._grid_was_available = False
            self.log(f"grid connection lost (grid voltage {volts or '-'} V)")
            await self._trigger("grid_lost", {})
        elif grid_available and not self._grid_was_available:
            self._grid_was_available = True
            self.log(f"grid connection restored (grid voltage {volts or '-'} V)")
            await self._trigger("grid_restored", {})

    async def _fire_battery_triggers(self) -> None:
        """Battery charging/discharging started (battery device only)."""
        if not self._is_battery:
            return
        state = self.get_capability_value("battery_charging_state")
        if not state or state == self._prev_charging_state:
            return
        if self._prev_charging_state is None:
            # First poll after startup — record state silently, no transition to fire.
            self._prev_charging_state = state
            return
        soc = float(self.get_capability_value("measure_battery") or 0)
        if state == "charge":
            await self._trigger("battery_charging_started", {"soc": soc})
        elif state == "discharge":
            await self._trigger("battery_discharging_started", {"soc": soc})
        self._prev_charging_state = state

    async def _fire_grid_meter_triggers(self) -> None:
        """Grid export/import started (grid meter device only)."""
        if not self._is_grid_meter:
            return
        grid_pwr = self.get_capability_value("measure_power")
        if grid_pwr is None:
            return
        power = float(grid_pwr)
        prev, self._prev_grid_flow = self._prev_grid_flow, _grid_flow(power, self._prev_grid_flow)
        # First poll after startup: record the state silently.
        if prev is None or self._prev_grid_flow in (prev, "idle"):
            return
        await self._trigger(f"grid_{self._prev_grid_flow}_started", {"power": abs(power)})

    async def _fire_data_updated_trigger(self, values: dict, power: float) -> None:
        """Fires every successful poll with current values as tokens."""
        tokens = {"power": power, "daily_production": 0.0, "battery_soc": 0.0, "grid_power": 0.0}
        for sname, cap in self._sensor_cap_map.items():
            v = values.get(sname)
            if v is None:
                continue
            if cap == "meter_power.today":
                tokens["daily_production"] = float(v)
            elif cap == "measure_battery":
                tokens["battery_soc"] = float(v)
            elif cap == "measure_power.grid":
                tokens["grid_power"] = float(v)
        await self._trigger("data_updated", tokens)


    async def _trigger(self, card_id: str, tokens: dict) -> None:
        """Fire a flow trigger card."""
        try:
            # Device trigger cards (they take a device argument): Python SDK API is
            # get_device_trigger_card(id).trigger(device, tokens). The JS-style
            # get_trigger_card(id).trigger(device, tokens, state) raised TypeError, so
            # no trigger ever fired — and the error was only logged at debug level.
            card = self.homey.flow.get_device_trigger_card(card_id)
            await card.trigger(self, tokens)
        except Exception as e:
            _LOGGER.warning(f"Flow trigger '{card_id}' failed: {e}")

    _has_warning: bool = False

    async def _clear_warning(self) -> None:
        if self._has_warning:
            self._has_warning = False
            await self.unset_warning()

    _first_error_reason: str | None = None  # captured at the start of the current outage

    async def _handle_error(self, error: Exception | None = None) -> None:
        reason = f"{type(error).__name__}: {error}" if error is not None else "unknown reason"
        self._consecutive_errors += 1
        if self._consecutive_errors == 1:
            self._first_error_reason = reason

        # Warning triangle — device stays available, tile shows last known values
        if self._consecutive_errors == _WARN_THRESHOLD:
            self.log(f"poll failed {self._consecutive_errors}x — showing warning "
                     f"| first={self._first_error_reason} latest={reason}")
            if not self._has_warning:
                self._has_warning = True
                await self.set_warning("Connection failed")

        # Timeline notification — fired once per outage after user-configured delay
        if not self._notification_sent:
            notify_min = self._safe_int("offlineNotifyMinutes", 0)
            if notify_min > 0:
                interval = max(35, self._safe_int("pollingInterval", 60))
                notify_errors = max(1, (notify_min * 60) // interval)
                if self._consecutive_errors >= notify_errors:
                    self._notification_sent = True
                    await self._notify_offline(notify_min)

        # Mark unavailable only after a very long outage (genuine persistent failure)
        if self._consecutive_errors == _ERROR_THRESHOLD:
            self.log(f"poll failed {self._consecutive_errors}x — marking unavailable "
                     f"| first={self._first_error_reason} latest={reason}")
            self._is_unavailable = True
            await self.set_unavailable("Connection failed")
        elif self._consecutive_errors > _ERROR_THRESHOLD:
            # Still down — repeat this at the same throttle as the routine heartbeat so a
            # diagnostic pulled hours into a long outage still shows recent failure detail,
            # without spamming set_unavailable() or the log on every single poll.
            if self._heartbeat_due():
                self.log(f"poll still failing ({self._consecutive_errors}x) "
                         f"| first={self._first_error_reason} latest={reason}")
        elif self._consecutive_errors < _WARN_THRESHOLD:
            self.log(f"poll error {self._consecutive_errors}/{_WARN_THRESHOLD} | {reason}")

    # ── Offline notifications ─────────────────────────────────────────────────

    async def _notify_offline(self, minutes: int) -> None:
        try:
            name = self.get_name()
        except Exception:
            name = "Deye inverter"
        try:
            await self.homey.notifications.create_notification({
                "excerpt": f"**{name}** offline for {minutes} min — logger unreachable"
            })
            self.log(f"Offline notification sent ({minutes} min)")
        except Exception as e:
            _LOGGER.debug(f"Offline notification failed: {e}")
        await self._trigger("logger_offline", {"minutes": minutes})

    async def _notify_recovery(self) -> None:
        try:
            name = self.get_name()
        except Exception:
            name = "Deye inverter"
        try:
            await self.homey.notifications.create_notification({
                "excerpt": f"**{name}** back online"
            })
            self.log("Recovery notification sent")
        except Exception as e:
            _LOGGER.debug(f"Recovery notification failed: {e}")
        await self._trigger("logger_online", {})

    # ── Night detection (astral) ──────────────────────────────────────────────

    def _get_sunrise_sunset(self) -> tuple[float, float] | None:
        """Returns (sunrise_utc, sunset_utc) as decimal UTC hours using astral.

        Result is cached per calendar day — sun times don't change within a day,
        so we only compute (and log) once per day instead of every poll.

        Everything is in UTC — no timezone conversion needed.
        Priority: manual solar_latitude/longitude → Homey geolocation."""
        try:
            today = datetime.now(UTC).date()
            if self._sun_cache and self._sun_cache[0] == today:
                return (self._sun_cache[1], self._sun_cache[2])

            lat = self._get_float_setting("solar_latitude")
            lng = self._get_float_setting("solar_longitude")

            from_geolocation = False
            if lat is None or lat == 0.0:
                lat = self.homey.geolocation.get_latitude()
                from_geolocation = True
            if lng is None or lng == 0.0:
                lng = self.homey.geolocation.get_longitude()
                from_geolocation = True

            if lat is None or lng is None or (lat == 0.0 and lng == 0.0):
                self.log("Night mode disabled — location not available (Homey location not configured?)")
                return None

            # Back-fill settings so the user can see which coordinates are in use.
            # Only written once per day (sun_cache miss), only when fields are still
            # at default 0 values, and only when geolocation returned a real fix.
            if from_geolocation and (lat != 0.0 or lng != 0.0):
                cur_lat = self._get_float_setting("solar_latitude")
                cur_lng = self._get_float_setting("solar_longitude")
                if (cur_lat is None or cur_lat == 0.0) and (cur_lng is None or cur_lng == 0.0):
                    async def _save_location(la: float, lo: float) -> None:
                        try:
                            await self.set_settings({
                                "solar_latitude":  round(la, 6),
                                "solar_longitude": round(lo, 6),
                            })
                        except Exception as exc:
                            _LOGGER.debug(f"Back-fill location settings failed: {exc}")
                    asyncio.create_task(_save_location(lat, lng))

            loc = LocationInfo(latitude=lat, longitude=lng)
            s   = sun(loc.observer, date=today, tzinfo=UTC)
            sr  = s["sunrise"].hour + s["sunrise"].minute / 60
            ss  = s["sunset"].hour  + s["sunset"].minute  / 60
            self._sun_cache = (today, sr, ss)
            self.log(f"Sun times (UTC): sunrise={sr:.2f}h sunset={ss:.2f}h lat={lat:.4f} lng={lng:.4f}")
            return (sr, ss)
        except Exception as e:
            self.log(f"Night mode disabled — sun calculation failed: {e}")
            return None

    def _is_night_time_from(self, sun_times: tuple[float, float] | None,
                            margin: float = 0.5) -> bool:
        """True when outside solar window.
        `margin` hours on both sides (default 30 min before sunrise / after sunset);
        a negative margin starts the night before sunset and ends it after sunrise.
        The post-sunset buffer covers the crepuscular period where the logger may
        still respond briefly after the official sunset time.

        For locations west of the UTC meridian (e.g. UTC-6), the sunset returned by
        astral can be on the next calendar day in UTC (sunset < sunrise). In that case
        the solar day wraps past midnight UTC and the night window is the inverse interval.
        """
        if sun_times is None:
            return False
        sunrise, sunset = sun_times
        try:
            now      = datetime.now(UTC)
            utc_hour = now.hour + now.minute / 60
            start = sunrise - margin
            end   = sunset  + margin

            if start < end:
                # Solar window falls within the same UTC day.
                return utc_hour < start or utc_hour >= end
            # Solar window crosses midnight UTC.
            return end <= utc_hour < start
        except Exception as e:
            self.log(f"Night time check failed ({e}) — assuming daytime")
            return False

    # ── Apply zeros ───────────────────────────────────────────────────────────

    async def _apply_zeros(self) -> None:
        caps = _BATTERY_NIGHT_ZERO if self._is_battery else _INVERTER_NIGHT_ZERO
        for cap in caps:
            if self.has_capability(cap):
                await self._set(cap, 0)
        if not self._is_battery and self.has_capability("alarm_generic"):
            await self._set("alarm_generic", False)
        self._last_power_w = 0.0

    # ── Wi-Fi info refresh ────────────────────────────────────────────────────

    async def _refresh_wifi_info(self, host: str) -> None:
        """Fetch SSID and RSSI from logger status page and update settings."""
        if not host:
            return
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(host, 80), timeout=5
            )
            request = (
                f"GET /status.html HTTP/1.0\r\n"
                f"Host: {host}\r\n"
                f"Authorization: Basic YWRtaW46YWRtaW4=\r\n"
                f"\r\n"
            )
            writer.write(request.encode())
            await writer.drain()
            data = b""
            try:
                while True:
                    chunk = await asyncio.wait_for(reader.read(4096), timeout=5)
                    if not chunk:
                        break
                    data += chunk
            except TimeoutError:
                pass
            writer.close()
            await writer.wait_closed()

            import re
            text = data.decode("latin-1", errors="replace")
            ssid_m = re.search(r'webdata_wifi_ssid\s*=\s*["\']([^"\']*)["\']', text)
            rssi_m = re.search(r'webdata_wifi_rssi\s*=\s*["\']?(-?\d+)', text)

            updates = {}
            if ssid_m:
                updates["wifiSsid"] = ssid_m.group(1)
            if rssi_m:
                rssi_val = int(rssi_m.group(1))
                updates["wifiRssi"] = f"{rssi_val} dBm" if rssi_val < 0 else f"{rssi_val}%"
            if updates:
                await self.set_settings(updates)
                self.log(f"Wi-Fi info updated: {updates}")
        except Exception as e:
            _LOGGER.debug(f"Wi-Fi info refresh failed: {e}")

    # ── Helpers ───────────────────────────────────────────────────────────────

    def _get_float_setting(self, key: str) -> float | None:
        """Return a device setting as float, or None if absent/invalid."""
        raw = self.get_setting(key)
        if raw in (None, ""):
            return None
        try:
            return float(raw)
        except (TypeError, ValueError):
            self.log(f"Ignoring invalid numeric setting {key}={raw!r}")
            return None

    async def _set(self, cap: str, value) -> None:
        try:
            await self.set_capability_value(cap, value)
        except Exception as e:
            _LOGGER.debug(f"set_capability_value({cap!r}, {value!r}) failed: {e}")


homey_export = DeyeDevice
