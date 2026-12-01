"""
Deye universal driver — supports all 4 Deye inverter models via Solarman V5.
Model selection: present all 4 options; user picks the correct one.
Capabilities are built dynamically from the selected YAML definition.
"""

import asyncio
import json
import logging
import os

from homey.driver import Driver
from app.lib.solarman_client import SolarmanClient
from app.lib import shared_poller as _poller_mod
from app.lib.capability_map import (
    build_capabilities, capability_title, BATTERY_CAPS, GRID_METER_CAPS, GRID_PHASE_CAPS, GRID_CAP_REMAP,
    BATTERY_SPLIT_CAP_TITLES, BATTERY_LEGACY_CAP, BATTERY_ENERGY_TITLE,
)

_LOGGER = logging.getLogger(__name__)

# ── Available Deye models (model_id → display name) ──────────────────────────
# Order matters for auto-detection tie-breaks: models probed earlier win ties
# in _detect_model() (it only replaces the leader on a strictly higher score).
# Microinverant variants are listed before deye_string on purpose — a real
# microinverter (2 or 4 MPPT) shares deye_string's core PV/production/grid
# registers but has no CT-based energy meter, so it ties deye_string's score
# once that block genuinely reads zero. Putting micro first means the tie goes
# to the narrower, correct claim; a real string inverter with a real energy
# meter still wins outright since that gives it a strictly higher score.
DEYE_MODELS: dict[str, str] = {
    "deye_micro_2mppt": "Deye Microinverter (2 MPPT) — SUN600G3/SUN800G3/SUN1000G3",
    "deye_micro":       "Deye Microinverter (4 MPPT) — SUN-M/SUN2000G3",
    "deye_string":      "Deye String Inverter (2/4 MPPT)",
    "deye_hybrid":      "Deye Hybrid (Battery + 2 MPPT)",
    "deye_sg04lp3":     "Deye SG04LP3 Hybrid 3-phase — SUN-8/10/12K",
    "deye_sg01hp3":     "Deye SG01HP3 Hybrid 3-phase HV — SUN-5…25K-SG01HP3",
}

# Never scored by _detect_model(): deye_sg01hp3 (HV battery) reads the same registers
# as deye_sg04lp3 with a different scale on PV/battery power and battery voltage, so
# the scores can't tell them apart. It is picked from register 0x0000 instead.
_UNSCORED_MODELS: frozenset[str] = frozenset({"deye_sg01hp3"})

# Register 0x0000 "Device" type codes (davidrapan/ha-solarman deye_p3.yaml) of the
# HV 3-phase family. 6 confirmed on a SUN-20K-SG01HP3 (forum #36). Only these codes
# decide the model so far — the other families keep the score method.
_HV_DEVICE_TYPES: frozenset[int] = frozenset({0x0006, 0x0007, 0x0008, 0x0600, 0x0601})


def _model_from_device_type(device_type: int | None) -> str | None:
    """Model that register 0x0000 settles on its own, or None to fall back to scoring."""
    return "deye_sg01hp3" if device_type in _HV_DEVICE_TYPES else None

# SOFAR models live in their own driver (drivers/sofar/) and are never probed by
# _detect_model(): SOFAR G3 uses a completely different register map (0x0404+),
# and Deye probes on a SOFAR return plausible-looking garbage.
SOFAR_MODELS: dict[str, str] = {
    "sofar_g3_hybrid":  "SOFAR G3 Hybrid 3-phase — ESI-T1 / HYD-3PH",
}

# Models whose "Alert" block is decoded by lib/fault_codes.py (Deye bit tables).
_FAULT_DECODE_MODELS: frozenset[str] = frozenset({
    "deye_hybrid", "deye_sg04lp3", "deye_sg01hp3", "deye_string",
})

# Models that share deye_string/deye_micro's register layout but derive PV
# power from V×I instead of reading a direct power register.
_DERIVED_PV_POWER_MODELS: frozenset[str] = frozenset({
    "deye_string", "deye_micro", "deye_micro_2mppt",
})

# Only hybrid models get a separate Grid Meter device.
# String/micro inverters show grid caps directly on the main inverter tile.
HYBRID_MODELS: frozenset[str] = frozenset({
    "deye_hybrid", "deye_sg04lp3", "deye_sg01hp3", "sofar_g3_hybrid",
})

# ── Capability icon SVG paths (relative to driver assets) ─────────────────────
# Applied to capabilitiesOptions at pairing time so each capability shows a
# custom icon in the Homey device detail view.
_ASSETS = "/drivers/deye/assets"

# Icons shared across device types (capability ID → SVG path)
_CAP_ICONS_COMMON: dict[str, str] = {
    "measure_power.solar":           f"{_ASSETS}/solar_power.svg",
    "measure_power.pv1":             f"{_ASSETS}/solar_panel.svg",
    "measure_power.pv2":             f"{_ASSETS}/solar_panel.svg",
    "measure_power.pv3":             f"{_ASSETS}/solar_panel.svg",
    "measure_power.pv4":             f"{_ASSETS}/solar_panel.svg",
    "measure_power.load":            f"{_ASSETS}/house_power.svg",
    "measure_power.grid":            f"{_ASSETS}/grid_power.svg",
    "measure_power.battery":         f"{_ASSETS}/battery_power.svg",
    "measure_power.battery_charging":    f"{_ASSETS}/battery_charging.svg",
    "measure_power.battery_discharging": f"{_ASSETS}/battery_discharged.svg",
    "meter_power.today":             f"{_ASSETS}/daily_production.svg",
    "meter_power":                   f"{_ASSETS}/solar_production.svg",
    "meter_power.battery_charged":   f"{_ASSETS}/battery_charged.svg",
    "meter_power.battery_discharged":f"{_ASSETS}/battery_discharged.svg",
    "meter_power.grid_import":       f"{_ASSETS}/daily_buy.svg",
    "meter_power.grid_export":       f"{_ASSETS}/daily_sell.svg",
    "meter_power.today_import":      f"{_ASSETS}/daily_buy.svg",
    "meter_power.today_export":      f"{_ASSETS}/daily_sell.svg",
    "measure_battery":               f"{_ASSETS}/battery.svg",
    "measure_temperature.battery":   f"{_ASSETS}/battery_temperature.svg",
    "battery_charging_state":        f"{_ASSETS}/battery_charging.svg",
    "alarm_generic":                 f"{_ASSETS}/grid_available.svg",
    "fault_description":             f"{_ASSETS}/fault_alarm_detail.svg",
    "measure_power.grid_l1":         f"{_ASSETS}/grid_power.svg",
    "measure_power.grid_l2":         f"{_ASSETS}/grid_power.svg",
    "measure_power.grid_l3":         f"{_ASSETS}/grid_power.svg",
}

# measure_power icon differs per device type
_CAP_ICON_POWER_BY_TYPE: dict[str, str] = {
    "inverter":    f"{_ASSETS}/inverter.svg",
    "battery":     f"{_ASSETS}/battery_power.svg",
    "grid_meter":  f"{_ASSETS}/grid_power.svg",
}


def _apply_cap_icons(opts: dict, device_type: str) -> dict:
    """Inject SVG icon paths into a capabilitiesOptions dict.

    Does not overwrite existing icon entries. Returns the mutated dict.
    """
    for cap_id, entry in opts.items():
        if "icon" in entry:
            continue
        icon = _CAP_ICONS_COMMON.get(cap_id)
        if icon is None and cap_id == "measure_power":
            icon = _CAP_ICON_POWER_BY_TYPE.get(device_type)
        if icon:
            entry["icon"] = icon
    return opts

_INVERTER_DEFS_DIR = os.path.join(os.path.dirname(__file__), "..", "..", "inverter_definitions")

# ── Advanced capabilities (excluded by default) ───────────────────────────────
# Shown only when the user enables "Advanced sensors" at pairing.
# These capabilities exist in the inverter definitions but are not needed for
# basic solar production monitoring and may be misleading or model-dependent.
#
# IMPORTANT: capabilities are fixed at device creation — cannot be changed
# after pairing without removing and re-adding the device.
#
# NOTE:
# - String inverters without CT frequently expose load/import/export counters that
#   are 0, unknown, or mirror production. Keep those optional by default.
# - Hybrid models have proven daily/total load-energy counters, so those should
#   stay in the standard capability set.
_BASE_ADVANCED_CAPS: frozenset[str] = frozenset({
    # Instantaneous power — often 0 or inaccurate on string inverters / not needed for basics
    "measure_power.load",           # Load Power
    "measure_power.grid",           # Grid Power (inverter internal CT)
    "measure_power.micro",          # Micro-inverter / Generator Power (hybrid diagnostic)
    "measure_power.apparent",       # Output Apparent Power (VA)
    "measure_power.reactive",       # Output Reactive Power (VAr)
    # Secondary temperature (Radiator / AC heatsink) — often -100 °C / absent on string
    "measure_temperature.radiator",
    # L2/L3 phase sensors (3-phase installations)
    "measure_voltage.l2", "measure_voltage.l3",
    "measure_current.l2", "measure_current.l3",
    # Grid energy totals (cumulative kWh bought/sold)
    "meter_power.grid_import",
    "meter_power.grid_export",
    # Signed output power per phase (3-phase hybrids, 633-635; - = taking power in)
    "measure_power.inverter_l1", "measure_power.inverter_l2", "measure_power.inverter_l3",
    # EV charger limit/mode (3-phase hybrids, registers 259-260) — only with a Deye EV charger
    "measure_power.ev_limit",
    "ev_charge_mode",
})

_STRING_OPTIONAL_CAPS: frozenset[str] = frozenset({
    # Daily energy (grid import/export + load) — reset every midnight
    "meter_power.today_import",
    "meter_power.today_export",
    "meter_power.grid_import",
    "meter_power.grid_export",
    "meter_power.today_load",
    "meter_power.load_total",
})


def _advanced_caps_for_model(model_id: str) -> frozenset[str]:
    """Return the capability IDs hidden by default for the selected model."""
    if model_id == "deye_string":
        return _BASE_ADVANCED_CAPS | _STRING_OPTIONAL_CAPS
    return _BASE_ADVANCED_CAPS


_STRING_OPTION_GROUPS: dict[str, frozenset[str]] = {
    "grid_import_export": frozenset({
        "meter_power.today_import",
        "meter_power.today_export",
        "meter_power.grid_import",
        "meter_power.grid_export",
        "meter_power.today_load",
        "meter_power.load_total",
    }),
    "radiator_temperature": frozenset({
        "measure_temperature.radiator",
    }),
}

# String-inverter values that only exist with a CT / energy meter wired. Without
# one they read 0 or "consumption" mirrors production — removable on demand via
# the "Remove CT meter values" maintenance button (device.py).
STRING_CT_CAPS: frozenset[str] = _STRING_OPTION_GROUPS["grid_import_export"] | {
    "measure_power.load", "measure_power.grid",
}


def _def_path(model_id: str) -> str:
    return os.path.join(_INVERTER_DEFS_DIR, f"{model_id}.json")


def _score_model_values(model_id: str, values: dict) -> int:
    """Domain-specific scoring for model auto-detection.

    Inspired by the Codex deye_auto_detect.py scanner — each check targets a
    physical quantity that should only be plausible for the correct model:

      +3   Running Status in known set (Standby / Normal / Fault…)
      +4   Grid Frequency in 45-65 Hz range
      +4   Daily production 0-250 kWh (plausible for a real day)
      +4   Total production > 0.1 kWh (ever produced anything)
      +2   per PV string voltage in 10-800 V
      +1   per PV string current > 0
      +10  Battery voltage 10-1000 V   (hybrid/sg04lp3 only)
      +8   Battery SOC 0-100 %         (hybrid/sg04lp3 only)
      +5   Battery current > 0         (hybrid/sg04lp3 only)
      +7   Battery power > 0           (hybrid/sg04lp3 only)
      -10  No battery data at all      (hybrid/sg04lp3 penalty)
    """
    def between(v, lo, hi):
        try:
            return lo <= float(v) <= hi
        except (TypeError, ValueError):
            return False

    score = 0

    # Running status — any known Deye status string counts
    status = values.get("Running Status")
    if status in {"Standby", "Self-test", "Normal", "Alarm", "Fault"}:
        score += 3

    # Grid frequency in the legal grid range (covers 50 Hz and 60 Hz countries)
    freq = values.get("Grid Frequency") or values.get("Frequency")
    if between(freq, 45, 65):
        score += 4

    # Daily production — 0 kWh (night / overcast) up to ~250 kWh on a big plant
    daily = values.get("Today Production") or values.get("Daily Production")
    if between(daily, 0, 250):
        score += 4

    # Lifetime production — anything above 0.1 kWh is proof the inverter ran
    total = values.get("Total Production")
    if between(total, 0.1, 10_000_000):
        score += 4

    # PV string voltages (10-800 V covers all common panel/string configs)
    pv_volts = [v for k, v in values.items()
                if k.startswith("PV") and "Voltage" in k and between(v, 10, 800)]
    score += len(pv_volts) * 2

    # PV string currents (only present and non-zero when the sun is up)
    pv_amps = [v for k, v in values.items()
               if k.startswith("PV") and "Current" in k and between(v, 0.01, 200)]
    score += len(pv_amps)

    # Energy meter registers (198-210) — present in deye_string but NOT deye_micro.
    # Rewards models that read the extra energy-meter block, giving string a clear
    # edge over micro even when both inverters share the core register layout.
    # Lower bounds exclude exact 0: a microinverter probed with the string profile
    # often reads back zero-filled memory for registers it doesn't implement, which
    # would otherwise look identical to "a real energy meter reporting no load yet"
    # and wrongly tip detection toward deye_string (seen on real Deye 2-MPPT G3
    # microinverters, which share deye_micro's core PV/production/grid registers).
    today_load = values.get("Today Load Consumption")
    total_load = values.get("Total Load Consumption")
    if between(today_load, 0.1, 250):     score += 2
    if between(total_load, 0.1, 1e7):     score += 2

    # Battery registers — only meaningful on hybrid models
    if model_id in HYBRID_MODELS:
        batt_v   = values.get("Battery Voltage")
        batt_soc = values.get("Battery SOC")
        batt_a   = values.get("Battery Current")
        batt_w   = values.get("Battery Power")

        has_battery = between(batt_v, 10, 1000) or between(batt_soc, 1, 100)
        if between(batt_v, 10, 1000):   score += 10
        if between(batt_soc, 0, 100):   score += 8
        if between(batt_a, 0.01, 500):  score += 5
        if between(batt_w, 0.1, 200_000): score += 7
        if not has_battery:
            score -= 10   # strongly penalise if no battery at all

    return score


def _load_sensors(model_id: str) -> list:
    path = _def_path(model_id)
    with open(path, encoding="utf-8") as f:
        definition = json.load(f)
    sensors = []
    for group in definition.get("parameters", []):
        for item in group.get("items", []):
            sensors.append(item)
    return sensors


async def _probe_model(host: str, serial: int, port: int, model_id: str) -> tuple[dict, int]:
    """Connect and read all register groups for one model. Returns (values, score)."""
    from app.lib.parser import ParameterParser
    from app.lib.v5_transport import V5Transport

    with open(_def_path(model_id), encoding="utf-8") as f:
        definition = json.load(f)
    m = V5Transport(host, serial, port=port, slave=1, timeout=5.0)
    await m.connect()
    try:
        params = ParameterParser(definition)
        for req in definition["requests"]:
            start, end, fc = req["start"], req["end"], req["mb_functioncode"]
            length = end - start + 1
            for _attempt in range(2):
                try:
                    if fc == 3:
                        raw = await m.read_holding_registers(register_addr=start, quantity=length)
                    else:
                        raw = await m.read_input_registers(register_addr=start, quantity=length)
                    params.parse(raw, start, length)
                    break
                except Exception as req_e:
                    if _attempt == 0:
                        await asyncio.sleep(0.5)  # brief recovery before retry
                    else:
                        _LOGGER.debug(
                            f"Model probe {model_id} request [{start}-{end}] skipped: {req_e}"
                        )
    finally:
        await m.disconnect()

    values = params.get_result()
    return values, _score_model_values(model_id, values)


async def _read_device_type(host: str, serial: int, port: int) -> int:
    """Register 0x0000 — inverter family (string, hybrid, LV/HV 3-phase…)."""
    from app.lib.v5_transport import V5Transport

    m = V5Transport(host, serial, port=port, slave=1, timeout=5.0)
    await m.connect()
    try:
        return (await m.read_holding_registers(register_addr=0, quantity=1))[0]
    finally:
        await m.disconnect()


async def _detect_model(host: str, serial: int, port: int = 8899) -> tuple[str, dict, int]:
    """
    Auto-detect the inverter model. Register 0x0000 (device type) settles the HV 3-phase
    family on its own; otherwise every register set is read and scored via
    _score_model_values() — see its docstring.
    Returns (model_id, parsed_values, best_score) for the winner (falls back to 'deye_string').
    A score of 0 means no live data was found (night-time / logger offline).

    Each model probe is capped at 10 s total (asyncio.wait_for) so that models with many
    register groups (e.g. deye_sg04lp3 has 7 requests × 5 s timeout each) cannot block
    the pairing wizard for minutes.
    """
    try:
        device_type = await asyncio.wait_for(_read_device_type(host, serial, port), timeout=10.0)
    except Exception as e:
        device_type = None
        _LOGGER.debug(f"Device type read failed: {e}")
    _LOGGER.info(f"Device type (0x0000): {device_type}")
    await asyncio.sleep(1.5)  # let logger fully close the TCP slot before the next read
    typed_model = _model_from_device_type(device_type)
    if typed_model:
        # The type register is authoritative; the probe only gathers values (for the
        # PV3/PV4 filter) and may score 0 at night — still a confident detection.
        try:
            values, score = await asyncio.wait_for(
                _probe_model(host, serial, port, typed_model), timeout=15.0
            )
        except Exception as e:
            _LOGGER.debug(f"Model probe {typed_model} failed: {e}")
            values, score = {}, 0
        _LOGGER.info(f"Detected model: {typed_model} from device type {device_type} (score={score})")
        return typed_model, values, max(score, 1)

    best_model  = "deye_string"
    # Start at 0: a model must have at least one non-zero sensor value to override
    # the default. Prevents night-time probes (all zeros) from picking the wrong model.
    best_score  = 0
    best_values: dict = {}

    for model_id in DEYE_MODELS:
        if model_id in _UNSCORED_MODELS:
            continue
        try:
            values, score = await asyncio.wait_for(
                _probe_model(host, serial, port, model_id), timeout=10.0
            )
            _LOGGER.info(f"Model probe {model_id}: score={score}")
            if score > best_score:
                best_score = score
                best_model = model_id
                best_values = values
        except TimeoutError:
            _LOGGER.warning(f"Model probe {model_id} timed out after 10 s — skipped")
        except Exception as e:
            _LOGGER.debug(f"Model probe {model_id} failed: {e}")

        await asyncio.sleep(1.5)  # let logger fully close the TCP slot before next probe

    _LOGGER.info(f"Detected model: {best_model} (score={best_score})")
    return best_model, best_values, best_score


async def _discover_loggers(timeout: float = 3.0) -> list[dict]:
    """
    UDP broadcast discovery — sends both known probe payloads to port 48899.

    Two payloads are used (matching davidrapan/ha-solarman scanner.py):
      1. "WIFIKIT-214028-READ"   — standard Solarman Wi-Fi stick (LSW-3/LSE-3)
      2. "HF-A11ASSISTHREAD"     — HF-A11 module used in some older/OEM loggers

    Both are broadcast; replies are "IP,MAC,Serial" CSV strings.
    Returns deduplicated list of {ip, mac, serial}.
    """
    DISCOVERY_PORT     = 48899
    DISCOVERY_PAYLOADS = [b"WIFIKIT-214028-READ", b"HF-A11ASSISTHREAD"]
    found: list[dict] = []
    seen: set[str] = set()

    loop = asyncio.get_event_loop()

    class _Protocol(asyncio.DatagramProtocol):
        def datagram_received(self, data: bytes, addr):
            try:
                parts = data.decode("latin-1").strip().split(",")
                if len(parts) < 3:
                    return
                ip  = parts[0].strip()
                mac = parts[1].strip()
                serial_str = parts[2].strip()
                if not ip or ip in seen or not serial_str.isdigit():
                    return
                seen.add(ip)
                found.append({"ip": ip, "mac": mac, "serial": int(serial_str)})
            except Exception:
                pass

        def error_received(self, exc):
            pass

        def connection_lost(self, exc):
            pass

    try:
        # Bind to port 48899: some Solarman loggers only reply to that source port.
        # Fall back to a random port if 48899 is already in use.
        for bind_port in (DISCOVERY_PORT, 0):
            try:
                transport, _ = await loop.create_datagram_endpoint(
                    _Protocol,
                    local_addr=("0.0.0.0", bind_port),
                    allow_broadcast=True,
                )
                break
            except OSError:
                if bind_port == 0:
                    raise
                _LOGGER.debug(f"UDP port {bind_port} busy — retrying with random port")
        for payload in DISCOVERY_PAYLOADS:
            transport.sendto(payload, ("<broadcast>", DISCOVERY_PORT))
            await asyncio.sleep(0.1)   # small gap so HF-A11 has time to arm
        await asyncio.sleep(timeout)
        transport.close()
    except Exception as e:
        _LOGGER.warning(f"UDP discovery error: {e}")

    return found


async def _fetch_logger_info(host: str) -> dict:
    """
    Fetch logger metadata from http://{host}/status.html (admin:admin).
    Returns a dict with keys: serial, mac, ssid, rssi (all may be None).
    """
    import re
    result: dict = {"serial": None, "mac": "", "ssid": "", "rssi": ""}
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(host, 80), timeout=5
        )
        request = (
            f"GET /status.html HTTP/1.0\r\n"
            f"Host: {host}\r\n"
            f"Authorization: Basic YWRtaW46YWRtaW4=\r\n"  # admin:admin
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

        text = data.decode("latin-1", errors="replace")

        def _var(name: str) -> str:
            m = re.search(rf'{name}\s*=\s*["\']?([^"\';\s]+)', text)
            return m.group(1) if m else ""

        sn = _var("webdata_sn")
        result["serial"] = int(sn) if sn.isdigit() else None
        result["mac"]    = _var("cover_sta_mac")
        result["ssid"]   = _var("cover_sta_ssid")
        rssi_raw         = _var("cover_sta_rssi")
        # RSSI is typically a hex string like "0x48" or decimal dBm
        if rssi_raw.startswith("0x"):
            try:
                rssi_int = int(rssi_raw, 16)
                # Convert unsigned byte to signed dBm (e.g. 0xC8 → -56 dBm)
                result["rssi"] = f"{rssi_int - 256} dBm" if rssi_int > 127 else f"{rssi_int} dBm"
            except ValueError:
                result["rssi"] = rssi_raw
        elif rssi_raw:
            try:
                rssi_int = int(rssi_raw.replace("%", "").strip())
                result["rssi"] = f"{rssi_int} dBm" if rssi_int < 0 else f"{rssi_int}%"
            except ValueError:
                result["rssi"] = rssi_raw

    except Exception as e:
        _LOGGER.debug(f"Logger info fetch failed: {e}")
    return result


async def _fetch_logger_serial(host: str) -> int | None:
    """Convenience wrapper — returns only the serial number."""
    return (await _fetch_logger_info(host))["serial"]


async def _fetch_logger_serial_udp(host: str, timeout: float = 2.0) -> int | None:
    """
    Send a UDP unicast discovery packet directly to the logger's IP and return its serial.

    The standard Solarman discovery payload works on both broadcast and unicast.
    This is more reliable than parsing the HTTP status page, which returns the
    INVERTER serial (webdata_sn) on some firmware versions instead of the
    LOGGER serial that the V5 protocol header requires.
    Returns None if the logger does not respond within timeout.
    """
    found_serial: list = [None]
    loop = asyncio.get_event_loop()

    class _Protocol(asyncio.DatagramProtocol):
        def datagram_received(self, data: bytes, addr):
            try:
                parts = data.decode("latin-1").strip().split(",")
                if len(parts) >= 3 and parts[2].strip().isdigit():
                    found_serial[0] = int(parts[2].strip())
            except Exception:
                pass

        def error_received(self, exc):
            pass

        def connection_lost(self, exc):
            pass

    try:
        transport, _ = await loop.create_datagram_endpoint(
            _Protocol,
            local_addr=("0.0.0.0", 0),
        )
        for payload in [b"WIFIKIT-214028-READ", b"HF-A11ASSISTHREAD"]:
            transport.sendto(payload, (host, 48899))
            await asyncio.sleep(0.1)
        await asyncio.sleep(timeout)
        transport.close()
    except Exception as e:
        _LOGGER.debug(f"UDP unicast to {host}:48899 failed: {e}")

    return found_serial[0]


def plan_device_capabilities(model_id: str, active_values: dict | None, advanced: bool,
                             string_optionals=None) -> dict[str, dict]:
    """Capabilities + options for each device a model creates, keyed by device
    type ("inverter", "battery", "grid_meter"; battery/grid only for hybrids).

    Single source of truth for pairing (on_list_devices) and for
    device.py restore_capabilities(), which re-adds missing capabilities on an
    existing device without re-pairing. `active_values` (parsed register
    values) only drives the PV3/PV4 "is it wired?" filter; empty = no filter.
    """
    active_values = active_values or {}
    sensors = _load_sensors(model_id)

    # Filter sensors that returned non-zero data during detection.
    # Purpose: exclude PV input channels that are not physically wired
    # (e.g. PV3/PV4 inputs on a 2-MPPT inverter always read 0).
    # Sensors that may legitimately read 0 at night (power, grid, temperature)
    # are always kept — their capabilities are structurally required by Homey.
    _ALWAYS_KEEP = {"Today Production", "Total Production", "Running Status"}
    _METER_KEYWORDS = ("energy", "production", "charged", "discharged",
                       "import", "export", "buy", "sell")
    import re as _re
    if active_values:
        def _keep(s: dict) -> bool:
            if s["name"] in _ALWAYS_KEEP:
                return True
            if "lookup" in s:
                return True
            name_lower = s["name"].lower()
            # Cumulative energy counters are always meaningful even when 0
            if any(kw in name_lower for kw in _METER_KEYWORDS):
                return True
            # Only filter PV-specific channel sensors (e.g. "PV1 Voltage",
            # "PV3 Current", "PV4 Power") based on actual detection values.
            # Unconnected PV inputs return 0 consistently; this excludes them
            # so the device doesn't show dead channels as capabilities.
            # Everything else (AC power, grid, temperature, frequency …) is
            # always kept — it may read 0 at night but the capability is real.
            if _re.search(r'\bpv\s*\d+\b', name_lower):
                # PV1 and PV2 are structural on every Deye model — always keep.
                # (deye_string/hybrid: 2-MPPT min; deye_sg04lp3: only has PV1/PV2;
                #  deye_micro: requires at least PV1/PV2 to operate.)
                # Filtering them out when detection runs near sunset leaves the
                # device without PV sub-caps and no measure_power.solar, which
                # causes the Energy Dashboard to fall back to AC Output Power.
                if _re.search(r'\bpv\s*[12]\b', name_lower):
                    return True
                # PV3/PV4 may be unconnected optional inputs — filter by values.
                return bool(active_values.get(s["name"]))
            return True
        sensors = [s for s in sensors if _keep(s)]

    caps, caps_opts = build_capabilities(sensors)

    # Hybrid models get a separate Grid Meter device — grid caps are split off.
    # String/micro inverters keep grid caps on the main inverter tile (no grid device).
    is_hybrid = model_id in HYBRID_MODELS

    battery_caps  = [c for c in caps if c in BATTERY_CAPS]
    grid_caps_raw = [c for c in caps if c in GRID_METER_CAPS] if is_hybrid else []
    inverter_caps = [c for c in caps
                     if c not in BATTERY_CAPS and (not is_hybrid or c not in GRID_METER_CAPS)]
    battery_opts  = {k: v for k, v in caps_opts.items() if k in BATTERY_CAPS}
    grid_opts_raw = ({k: v for k, v in caps_opts.items() if k in GRID_METER_CAPS}
                     if is_hybrid else {})
    inverter_opts = {k: v for k, v in caps_opts.items()
                     if k not in BATTERY_CAPS and (not is_hybrid or k not in GRID_METER_CAPS)}

    advanced_caps = set(_advanced_caps_for_model(model_id))
    if model_id == "deye_string":
        for selected in set(string_optionals or ()):
            advanced_caps.difference_update(_STRING_OPTION_GROUPS.get(selected, frozenset()))

    # ── Strip advanced capabilities unless user opted in ───────────────
    # Battery caps and grid meter caps are already separated above and are
    # never affected by this filter (they're structurally required for hybrids).
    if not advanced:
        inverter_caps = [c for c in inverter_caps if c not in advanced_caps]
        inverter_opts = {k: v for k, v in inverter_opts.items() if k not in advanced_caps}
        grid_caps_raw = [c for c in grid_caps_raw if c not in GRID_PHASE_CAPS]
        grid_opts_raw = {k: v for k, v in grid_opts_raw.items() if k not in GRID_PHASE_CAPS}

    # NOTE: PV string / AC connection Voltage+Current (PV_DETAIL_CAPS,
    # AC_DETAIL_CAPS) are paired normally like any other capability —
    # they default to shown (showPvDetail/showAcDetail default to true
    # in driver.compose.json) so existing users see no change. Anyone
    # who wants a cleaner tile can uncheck those settings after pairing;
    # device.py's _sync_detail_caps() removes them without re-pairing.

    # ── Inject derived PV1/PV2 power for string/micro ────────────────
    # deye_string and both micro variants have no direct PV-power registers.
    # Power is computed at runtime as V×I (see device.py _on_values).
    # We add the capability explicitly here so the Energy Dashboard picks
    # it up and so the pv_caps check below includes them.
    if model_id in _DERIVED_PV_POWER_MODELS:
        for cap_id, title in (
            ("measure_power.pv1", "PV1 Power"),
            ("measure_power.pv2", "PV2 Power"),
        ):
            if cap_id not in inverter_caps:
                inverter_caps.append(cap_id)
                inverter_opts[cap_id] = {"title": capability_title(title)}

    # Decoded fault/alarm detail — register block 101-106 ("Warning
    # message word 1-2" + "Fault information word 1-4") is confirmed
    # present on deye_string too by Deye's official Modbus protocol
    # V118 doc (covers Single Phase, String & Microinverters), same
    # layout as the hybrid "Alert" block. See lib/fault_codes.py.
    if model_id in _FAULT_DECODE_MODELS and "fault_description" not in inverter_caps:
        inverter_caps.append("fault_description")
        # Empty entry so _apply_cap_icons() (below) picks it up and
        # injects the icon — the capability's own base title
        # ("Fault / Alarm Detail") is used as-is, no override needed.
        inverter_opts["fault_description"] = {}

    # Add measure_power.solar for inverters with PV sub-capabilities or Input Power.
    # Points Energy Dashboard to solar-only production (not AC output).
    # Note: Input Power (DC from PV array) also maps to measure_power.solar via
    # capability_map — avoid inserting a duplicate if it's already present.
    pv_caps = [c for c in inverter_caps if c.startswith("measure_power.pv")]
    has_solar = "measure_power.solar" in inverter_caps
    if pv_caps and not has_solar:
        inverter_caps = ["measure_power.solar"] + inverter_caps
        inverter_opts["measure_power.solar"] = {"title": capability_title("Solar Power (DC Input)")}
    elif has_solar and "measure_power.solar" not in inverter_opts:
        inverter_opts["measure_power.solar"] = {"title": capability_title("Solar Power (DC Input)")}
    produced_cap = "measure_power.solar" if (pv_caps or has_solar) else "measure_power"

    plan: dict[str, dict] = {"inverter": {
        "caps": inverter_caps,
        "opts": _apply_cap_icons(inverter_opts, "inverter"),
        "produced_cap": produced_cap,
    }}

    if battery_caps:
        batt_caps_final = list(battery_caps)
        batt_opts_final = dict(battery_opts)
        if BATTERY_LEGACY_CAP in batt_caps_final:
            # Energy Dashboard needs measure_power (signed, + = charging) to
            # track charge/discharge flow — hidden from the device card, where
            # the never-negative Charge/Discharge Power pair is shown instead.
            batt_caps_final.insert(0, "measure_power")
            batt_opts_final["measure_power"] = {
                "title": capability_title(BATTERY_ENERGY_TITLE),
                "uiComponent": None,
            }
            for i, (cap_id, title) in enumerate(BATTERY_SPLIT_CAP_TITLES.items(), start=1):
                batt_caps_final.insert(i, cap_id)
                batt_opts_final[cap_id] = {"title": capability_title(title)}
            # New devices start without the legacy signed value (showBatterySigned
            # off); existing devices keep it — see device.py _sync_battery_legacy_cap.
            batt_caps_final.remove(BATTERY_LEGACY_CAP)
            batt_opts_final.pop(BATTERY_LEGACY_CAP, None)
        # Charge/discharge state is derived from Battery Power in device.py —
        # add it even when the register map has no status register (SOFAR).
        if "battery_charging_state" not in batt_caps_final:
            batt_caps_final.append("battery_charging_state")
            batt_opts_final["battery_charging_state"] = {"title": capability_title("Battery Status")}
        plan["battery"] = {"caps": batt_caps_final, "opts": _apply_cap_icons(batt_opts_final, "battery")}

    if grid_caps_raw:
        # Remap internal cap IDs to standard Homey Energy names for a cumulative sensor
        grid_caps_final = [GRID_CAP_REMAP.get(c, c) for c in grid_caps_raw]
        grid_opts_final = {GRID_CAP_REMAP.get(k, k): v for k, v in grid_opts_raw.items()}
        # Fix titles for remapped caps
        if "meter_power" in grid_opts_final:
            grid_opts_final["meter_power"]["title"] = capability_title("Grid Import Energy")
        if "meter_power.exported" in grid_opts_final:
            grid_opts_final["meter_power.exported"] = {"title": capability_title("Grid Export Energy")}
        if "measure_power.grid" in grid_opts_final:
            grid_opts_final["measure_power.grid"]["title"] = capability_title("Grid Power")
        # Add base measure_power cap so Homey Energy can track live grid consumption.
        # measurePowerConsumedCapability requires a base measure_power (not a sub-cap).
        if "measure_power.grid" in grid_caps_final and "measure_power" not in grid_caps_final:
            grid_caps_final = ["measure_power"] + grid_caps_final
            grid_opts_final["measure_power"] = {"title": capability_title("Grid Power (Live)")}
        plan["grid_meter"] = {"caps": grid_caps_final, "opts": _apply_cap_icons(grid_opts_final, "grid_meter")}

    return plan


class DeyeDriver(Driver):
    # Overridden by drivers/sofar/driver.py.
    MODELS: dict[str, str] = DEYE_MODELS
    AUTO_DETECT: bool = True       # False → skip register-map scoring, use the only model
    DEVICE_ID_PREFIX: str = "deye"

    async def on_init(self) -> None:
        self.log("DeyeDriver init")

    async def on_pair(self, session) -> None:
        self.log("onPair started")

        found: dict = {}           # stores {host, serial} after login
        confirmed: dict = {}       # stores {model_id} after confirm step

        async def on_login(data: dict) -> dict:
            """
            Fast path: discover logger + verify connectivity. No model detection here.
            Returns {host, serial} so login.html can show the tile immediately.
            Model detection runs in on_get_detected_model (called next by login.html).
            """
            nonlocal found
            host       = str(data.get("username", "")).strip()
            serial_str = str(data.get("password", "")).strip()

            # ── Auto-discovery when IP is left blank ──────────────────────────
            if not host:
                self.log("No IP entered — scanning network for Solarman loggers (UDP)...")
                loggers = await _discover_loggers(timeout=3.0)
                self.log(f"UDP scan found: {loggers}")
                if not loggers:
                    raise Exception(
                        "No Solarman logger found on network. "
                        "Enter the IP address manually."
                    )
                # Use first discovered logger — fetch additional info via HTTP
                logger_info = await _fetch_logger_info(loggers[0]["ip"])
                found = {
                    "host":   loggers[0]["ip"],
                    "serial": loggers[0]["serial"],
                    "mac":    logger_info["mac"] or loggers[0].get("mac", ""),
                    "ssid":   logger_info["ssid"],
                    "rssi":   logger_info["rssi"],
                }
                self.log(f"Auto-discovered: {found}")
                return {"host": found["host"], "serial": found["serial"]}

            # ── Manual IP entry ───────────────────────────────────────────────
            parts = host.split(".")
            if len(parts) != 4 or not all(p.isdigit() and 0 <= int(p) <= 255 for p in parts):
                raise Exception(f"Invalid IP address: {host}")

            # Resolve serial
            serial: int | None = None
            if serial_str and serial_str.isdigit():
                serial = int(serial_str)
            else:
                # UDP unicast to the specific IP first — gives the LOGGER serial
                # (the V5 protocol header serial printed on the Wi-Fi stick sticker).
                # HTTP webdata_sn on some firmware returns the INVERTER serial instead,
                # which is different and causes all data reads to fail.
                self.log(f"No serial — trying UDP unicast to {host}")
                serial = await _fetch_logger_serial_udp(host, timeout=2.0)
                if serial:
                    self.log(f"Serial from UDP unicast: {serial}")
                else:
                    self.log("UDP unicast returned nothing — falling back to HTTP")
                    serial = await _fetch_logger_serial(host)
                    if serial:
                        self.log(f"Serial from HTTP: {serial}")

            if serial is None:
                raise Exception(
                    "Cannot auto-detect logger serial. "
                    "Enter the serial number printed on the logger sticker."
                )

            # Quick connectivity test before returning to the UI
            client = SolarmanClient(host, serial)
            async with _poller_mod.exclusive(serial):
                ok = await client.test_connection()
            if not ok:
                raise Exception(
                    f"Cannot connect to Solarman logger at {host}. "
                    "Check IP, serial number, and that port 8899 is reachable."
                )

            found = {"host": host, "serial": serial}
            self.log(f"login OK — host:{host} serial:{serial}")
            return {"host": found["host"], "serial": found["serial"]}

        async def on_get_detected_model(data: dict = None) -> dict:
            """
            Called by login.html right after the tile appears.
            Runs model detection (may take up to ~45 s) and returns the result.
            login.html shows an inline 'Detecting model…' spinner while waiting.
            """
            if not found:
                raise Exception("No logger found — go back and try again.")
            if not confirmed and not self.AUTO_DETECT:
                # Single-vendor driver: the model is known. Still read it once so the
                # PV3/PV4 filter in list_devices sees real values.
                model_id = next(iter(self.MODELS))
                self.log(f"Reading {model_id} registers from {found['host']}...")
                try:
                    async with _poller_mod.exclusive(found["serial"]):
                        active_values, _ = await asyncio.wait_for(
                            _probe_model(found["host"], found["serial"], 8899, model_id),
                            timeout=15.0,
                        )
                except Exception as e:
                    self.log(f"Probe of {model_id} failed ({e}) — keeping all PV channels")
                    active_values = {}
                confirmed["model_id"] = model_id
                confirmed["active_values"] = active_values
                confirmed["score"] = 1
            if not confirmed:
                self.log(f"Running model detection for {found['host']}...")
                async with _poller_mod.exclusive(found["serial"]):
                    detected_id, active_values, det_score = await _detect_model(
                        found["host"], found["serial"]
                    )
                self.log(f"Detection result: {detected_id} (score={det_score})")
                confirmed["model_id"] = detected_id
                confirmed["active_values"] = active_values
                confirmed["score"] = det_score
            return {
                "detected":      confirmed["model_id"],
                "models":        self.MODELS,
                "auto_confirmed": confirmed.get("score", 0) > 0,
            }

        async def on_confirm_model(data: dict) -> bool:
            """Called when user clicks Add Inverter in login.html."""
            model_id = data.get("model", "")
            if model_id not in self.MODELS:
                raise Exception(f"Unknown model: {model_id}")
            if model_id != confirmed.get("model_id"):
                # active_values came from probing a different register map; the PV3/PV4
                # filter in list_devices would read the wrong names. Re-probe the chosen
                # model, or drop the values (no filtering) if the logger doesn't answer.
                try:
                    async with _poller_mod.exclusive(found["serial"]):
                        values, _ = await asyncio.wait_for(
                            _probe_model(found["host"], found["serial"], 8899, model_id),
                            timeout=15.0,
                        )
                    confirmed["active_values"] = values
                except Exception as e:
                    self.log(f"Re-probe of {model_id} failed ({e}) — keeping all PV channels")
                    confirmed["active_values"] = {}
            confirmed["model_id"] = model_id
            confirmed["advanced"] = bool(data.get("advanced", False))
            confirmed["string_optionals"] = {
                key for key in _STRING_OPTION_GROUPS
                if bool(data.get(key, False))
            }
            self.log(f"Model confirmed: {model_id}  advanced={confirmed['advanced']}")
            return True

        async def on_list_devices(data: dict = None) -> list:
            if not found:
                raise Exception("No logger found — go back and try again.")
            if not confirmed:
                raise Exception("No model confirmed — go back and try again.")

            host         = found["host"]
            serial       = found["serial"]
            mac          = found.get("mac", "")
            ssid         = found.get("ssid", "")
            rssi         = found.get("rssi", "")
            model_id     = confirmed["model_id"]
            active_values = confirmed.get("active_values", {})

            plan = plan_device_capabilities(
                model_id, active_values, bool(confirmed.get("advanced", False)),
                confirmed.get("string_optionals", set()),
            )
            inverter_caps = plan["inverter"]["caps"]
            produced_cap  = plan["inverter"]["produced_cap"]
            battery_caps  = plan.get("battery", {}).get("caps", [])
            grid_caps_raw = plan.get("grid_meter", {}).get("caps", [])

            base_settings = {
                "host":            host,
                "loggerSerial":    serial,
                "port":            8899,
                "slaveId":         1,
                "model":           model_id,
                "pollingInterval": 60,
                "loggerMac":       mac,
                "wifiSsid":        ssid,
                "wifiRssi":        rssi,
            }

            self.log(f"list_devices — model:{model_id} host:{host} "
                     f"inverter_caps:{len(inverter_caps)} battery_caps:{len(battery_caps)} "
                     f"grid_caps:{len(grid_caps_raw)}")

            devices = [{
                "name": f"{self.MODELS[model_id]} — Inverter",
                "icon": "/icon_inverter.svg",
                "data": {"id": f"{self.DEVICE_ID_PREFIX}_{serial}_inverter"},
                "class": "solarpanel",
                "capabilities": inverter_caps,
                "capabilitiesOptions": plan["inverter"]["opts"],
                "energy": {
                    "measurePowerProducedCapability": produced_cap,
                    "meterPowerExportedCapability":   "meter_power",
                },
                "settings": {**base_settings, "device_type": "inverter", "is_hybrid": bool(battery_caps)},
            }]

            if battery_caps:
                devices.append({
                    "name": f"{self.MODELS[model_id]} — Battery",
                    "icon": "/icon_battery.svg",
                    "data": {"id": f"{self.DEVICE_ID_PREFIX}_{serial}_battery"},
                    "class": "battery",
                    "capabilities": battery_caps,
                    "capabilitiesOptions": plan["battery"]["opts"],
                    "energy": {
                        "homeBattery": True,
                        "meterPowerImportedCapability": "meter_power.battery_charged",
                        "meterPowerExportedCapability": "meter_power.battery_discharged",
                    },
                    "settings": {**base_settings, "device_type": "battery", "showBatterySigned": False},
                })
                self.log(f"Battery device — caps:{battery_caps}")
            else:
                self.log("No battery caps detected — battery device skipped")

            if grid_caps_raw:
                devices.append({
                    "name": f"{self.MODELS[model_id]} — Meter",
                    "icon": "/icon_grid.svg",
                    "data": {"id": f"{self.DEVICE_ID_PREFIX}_{serial}_grid"},
                    "class": "sensor",
                    "capabilities": grid_caps_raw,
                    "capabilitiesOptions": plan["grid_meter"]["opts"],
                    "energy": {
                        "cumulative": True,
                        "cumulativeImportedCapability": "meter_power",
                        "cumulativeExportedCapability": "meter_power.exported",
                        "measurePowerConsumedCapability": "measure_power",
                    },
                    "settings": {**base_settings, "device_type": "grid_meter"},
                })
                self.log(f"Grid meter device — caps:{grid_caps_raw}")
            else:
                self.log("No grid caps detected — grid meter device skipped")

            return devices

        session.set_handler("login", on_login)
        session.set_handler("get_detected_model", on_get_detected_model)
        session.set_handler("confirm_model", on_confirm_model)
        session.set_handler("list_devices", on_list_devices)

    async def on_repair(self, session, device) -> None:
        """
        Repair flow — lets the user re-detect the model or fix the logger IP
        without removing and re-adding the device. Also offers an "Advanced"
        checkbox to add the sensors normally only available by checking
        Advanced at pairing time (see DeyeDevice.restore_capabilities) —
        add-only, never removes. Changing between string and hybrid, or
        adding the Grid Meter's advanced sensors, still requires re-pairing.
        """
        self.log(f"onRepair started for device {device.get_id()}")

        def _device_data() -> dict:
            try:
                data = device.get_data()
                return data if isinstance(data, dict) else {}
            except Exception:
                return {}

        def _current_host() -> str:
            data = _device_data()
            return str(
                device.get_setting("host")
                or data.get("host")
                or data.get("ip")
                or ""
            ).strip()

        def _current_serial() -> int:
            raw = device.get_setting("loggerSerial") or _device_data().get("serial") or 0
            try:
                serial = int(str(raw).strip() or 0)
                if serial > 0:
                    return serial
            except (TypeError, ValueError):
                pass

            # Older devices store only data.id like "deye_1782317166_inverter".
            import re as _re
            match = _re.search(r"[a-z]+_(\d+)_", str(_device_data().get("id", "")))
            return int(match.group(1)) if match else 0

        def _current_model() -> str:
            return str(device.get_setting("model") or _device_data().get("model") or "deye_string").strip()

        async def on_get_current(data=None) -> dict:
            host = _current_host()
            serial = _current_serial()
            model = _current_model()
            self.log(
                f"Repair current — host:{host or '<empty>'} serial:{serial} "
                f"model:{model} data:{_device_data()}"
            )
            models = dict(self.MODELS)
            if model not in models:
                models[model] = {**DEYE_MODELS, **SOFAR_MODELS}.get(model, model)
            return {
                "host":   host,
                "serial": serial,
                "model":  model,
                "models": models,
            }

        async def on_run_detection(data=None) -> dict:
            data = data or {}
            host   = str(data.get("host") or _current_host()).strip()
            serial = _current_serial()
            if not host:
                raise Exception("No IP configured — enter an IP address and save first.")
            parts = host.split(".")
            if len(parts) != 4 or not all(p.isdigit() and 0 <= int(p) <= 255 for p in parts):
                raise Exception(f"Invalid IP address: {host}")
            if serial <= 0:
                raise Exception("No logger serial configured — re-pair the device.")
            if not self.AUTO_DETECT:
                return {"detected": _current_model(), "models": self.MODELS, "auto_confirmed": True}
            self.log(f"Repair: running detection on {host} serial={serial}")
            async with _poller_mod.exclusive(serial):
                detected, _, score = await _detect_model(host, serial)
            self.log(f"Repair detection: {detected} (score={score})")
            return {
                "detected":      detected,
                "models":        self.MODELS,
                "auto_confirmed": score > 0,
            }

        async def on_save_repair(data: dict) -> bool:
            current_model = _current_model()
            current_host  = _current_host()
            model = str(data.get("model") or current_model).strip()
            host  = str(data.get("host")  or current_host).strip()
            # current_model may be outside self.MODELS: SOFAR devices paired through the
            # Deye driver in 1.4.12, before SOFAR got its own driver.
            if model and model != current_model and model not in self.MODELS:
                raise Exception(f"Unknown model: {model}")
            new_settings: dict = {}
            if model and model != current_model:
                new_settings["model"] = model
            if host and host != current_host:
                parts = host.split(".")
                if len(parts) != 4 or not all(p.isdigit() and 0 <= int(p) <= 255 for p in parts):
                    raise Exception(f"Invalid IP address: {host}")
                new_settings["host"] = host
            if new_settings:
                self.log(f"Repair: applying settings {new_settings}")
                await device.set_settings(new_settings)
                # set_settings() from code doesn't trigger on_settings — apply explicitly.
                await device.apply_connection_settings(new_settings)

            if bool(data.get("advanced")):
                try:
                    await device.restore_capabilities()
                except Exception as e:
                    self.log(f"Repair: adding advanced capabilities failed: {e}")

            return True

        session.set_handler("get_current",   on_get_current)
        session.set_handler("run_detection", on_run_detection)
        session.set_handler("save_repair",   on_save_repair)


homey_export = DeyeDriver
