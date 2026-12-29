"""
Core checks that run without a Homey: register parsing, capability mapping and
the pairing capability plan. Run: python3 tests/test_core.py
"""

import asyncio
import datetime
import json
import os
import sys
import types

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# The app imports itself as the `app` package and needs the Homey SDK; stub both.
_app = types.ModuleType("app")
_app.__path__ = [REPO]
sys.modules["app"] = _app
for name, attrs in (("homey", {}), ("homey.driver", {"Driver": object}), ("homey.device", {"Device": object})):
    sys.modules[name] = types.SimpleNamespace(**attrs)
# astral ships in python_packages/ only after a Homey build; the tests don't need it.
for name, attrs in (("astral", {"LocationInfo": object}), ("astral.sun", {"sun": None})):
    sys.modules.setdefault(name, types.SimpleNamespace(**attrs))

from app.lib.parser import ParameterParser  # noqa: E402
from app.lib.capability_map import get_sensor_capability_map  # noqa: E402
from app.drivers.deye.driver import (  # noqa: E402
    DEYE_MODELS, SOFAR_MODELS, _model_from_device_type, plan_device_capabilities,
)


def load_definition(model: str) -> dict:
    with open(os.path.join(REPO, "inverter_definitions", f"{model}.json"), encoding="utf-8") as f:
        return json.load(f)


def parse(definition: dict, regs: dict[int, int]) -> dict:
    p = ParameterParser(definition)
    for r in definition["requests"]:
        start, end = r["start"], r["end"]
        p.parse([regs.get(a, 0) for a in range(start, end + 1)], start, end - start + 1)
    return p.get_result()


def test_signed_two_complement():
    for raw, expected in ((65535, -1), (32768, -32768), (32767, 32767), (0, 0)):
        d = {"parameters": [{"items": [{"name": "x", "rule": 2, "registers": [0]}]}]}
        assert parse({**d, "requests": [{"start": 0, "end": 0}]}, {0: raw})["x"] == expected, raw


def test_sofar_dumps_match_inverter_display():
    # Values read on the SOFAR display / app at the same moment (issues #7, #8).
    with open(os.path.join(REPO, "tests", "fixtures", "sofar_g3_dumps.json"), encoding="utf-8") as f:
        dumps = json.load(f)
    definition = load_definition("sofar_g3_hybrid")
    expected = {
        # Deye convention used by device.py: Battery Power + = discharging; grid + = import.
        "charging":    {"Battery SOC": 90, "Battery Power": -2470, "Total Grid Power": -1420,
                        "PV1 Power": 3480, "Total Load Power": 1750, "Daily Production": 7},
        "discharging": {"Battery SOC": 65, "Battery Power": 2410, "Total Grid Power": 0,
                        "PV1 Power": 1150, "Total Load Power": 4300, "Daily Production": 33.22},
    }
    for name, want in expected.items():
        values = parse(definition, {int(k, 16): v for k, v in dumps[name].items()})
        for key, val in want.items():
            assert abs(values[key] - val) < 1e-6, (name, key, values[key], val)


def test_deye_registers_match_official_doc():
    # Deye Modbus protocol V118: 198/199 load power and 203/204 meter power are 1 W,
    # meter power is signed with "buying negative, selling positive". The app shows
    # grid power + = import, so buying 1500 W must read +1500.
    regs = {198: 2500, 199: 0, 203: 0x10000 - 1500, 204: 0xFFFF}
    values = parse(load_definition("deye_string"), regs)
    assert values["Load Power"] == 2500, values["Load Power"]
    assert values["Grid Power"] == 1500, values["Grid Power"]
    # Hybrid load power is signed (sunsynk and davidrapan agree): 0xFF9C is -100 W.
    assert parse(load_definition("deye_hybrid"), {178: 0xFF9C})["Total Load Power"] == -100


def test_hv_profile_differs_from_lv_only_in_hv_scales():
    # davidrapan deye_p3.yaml scale lists [LV, HV]: PV power [1, 10], battery power
    # [1, 10], battery voltage [0.01, 0.1]. Same raw registers, 10x apart.
    regs = {672: 520, 590: 0x10000 - 300, 587: 4012, 588: 55, 586: 1250}  # 586: 25 °C
    lv = parse(load_definition("deye_sg04lp3"), regs)
    hv = parse(load_definition("deye_sg01hp3"), regs)
    assert (lv["PV1 Power"], hv["PV1 Power"]) == (520, 5200)
    assert (lv["Battery Power"], hv["Battery Power"]) == (-300, -3000)
    assert (round(lv["Battery Voltage"], 2), round(hv["Battery Voltage"], 1)) == (40.12, 401.2)
    assert lv["Battery SOC"] == hv["Battery SOC"] == 55
    hv_scaled = {"PV1 Power", "PV2 Power", "Battery Power", "Battery Voltage"}
    def items(model):
        return {s["name"]: {k: v for k, v in s.items() if k != "scale" or s["name"] not in hv_scaled}
                for g in load_definition(model)["parameters"] for s in g["items"]}
    assert items("deye_sg04lp3") == items("deye_sg01hp3")
    assert load_definition("deye_sg04lp3")["requests"] == load_definition("deye_sg01hp3")["requests"]


def test_three_phase_out_of_range_value_does_not_drop_the_poll():
    # A sunny day on a 20 kW unit passes 100 kWh and a battery in a cold garage goes
    # below 1 °C: both are real readings. Garbage (or no battery: raw 0 = -100 °C)
    # drops only that value, never the rest of the dataset.
    for model in ("deye_sg04lp3", "deye_sg01hp3"):
        d = load_definition(model)
        values = parse(d, {529: 1505, 534: 10000, 586: 950, 588: 50})
        assert values["Daily Production"] == 150.5 and values["Battery Temperature"] == -5, model
        values = parse(d, {529: 0xFFFF, 534: 10000, 586: 0, 588: 50, 609: 5000})
        assert "Daily Production" not in values and "Battery Temperature" not in values, model
        assert (values["Total Production"], values["Battery SOC"], values["Grid Frequency"]) == (1000, 50, 50)


# Real readings from maxbanton/hass-deye-local's tests (MIT). The 10K reports grid and
# load in 10 W and battery current in 0.1 A; the 6K uses the documented units.
HYBRID_10K = {150: 2132, 160: 1856, 169: 385, 172: 385, 175: 63900, 178: 221,
              183: 5452, 190: 64129, 191: 65278}
HYBRID_6K = {150: 2274, 160: 140, 167: 32, 169: 32, 170: 43, 172: 43, 175: 65495, 178: 0,
             183: 5355, 190: 65492, 191: 65452}


def test_hybrid_10x_units():
    from app.lib.hybrid_units import UnitDetector
    d = load_definition("deye_hybrid")
    raw = parse(d, HYBRID_10K)
    units = UnitDetector()
    # Three polls in a row must agree before anything changes.
    assert [units.apply(dict(raw))["Total Grid Power"] for _ in range(3)] == [385, 385, 3850]
    v = units.apply(dict(raw))
    assert (v["Total Load Power"], v["Total Power"], v["Battery Power"]) == (2210, -1636, -1407)
    assert v["Battery Current"] == -25.8                      # -1407 W / 54.5 V
    # After a restart the stored units apply from the first poll, also at low power.
    again = UnitDetector()
    again.restore(sorted(units.coarse))
    assert again.apply({"Total Grid Power": 12, "Total Load Power": 12, "Total Power": 0})["Total Grid Power"] == 120

    # Documented units stay as they are: idle, and at 3 kW.
    busy = {"Total Grid Power": -1000, "Total Load Power": 2000, "Total Power": 3000,
            "Battery Voltage": 52.0, "Battery Power": 1040, "Battery Current": 20.0}
    for values in (parse(d, HYBRID_6K), busy):
        units = UnitDetector()
        for _ in range(5):
            assert units.apply(dict(values)) == values and not units.coarse
    # Loads wired before the inverter: the balance alone would look like 10 W units,
    # the inverter's own grid port shows it isn't.
    upstream = {"Total Grid Power": -200, "Total Load Power": 300, "Total Power": 5000,
                "Internal CT L1 Power": -4700, "Grid Voltage L1": 230.0, "Grid Current L1": -20.5}
    units = UnitDetector()
    for _ in range(5):
        assert units.apply(dict(upstream)) == upstream
    units.restore(["power"])          # too late: this run has its own readings
    assert not units.coarse
    # A wrong stored unit corrects itself.
    wrong = UnitDetector()
    wrong.restore(["power"])
    for _ in range(3):
        out = wrong.apply(dict(busy))
    assert out == busy


def test_10x_units_survive_a_restart():
    from app.lib.hybrid_units import UnitDetector
    dev = _fake_deye_device("deye_hybrid")
    dev._units = UnitDetector()
    asyncio.run(dev._store_units())
    assert dev.logs == [] and "coarseUnits" not in dev.store
    dev._units.coarse.add("power")
    asyncio.run(dev._store_units())
    asyncio.run(dev._store_units())
    assert dev.store["coarseUnits"] == ["power"] and len(dev.logs) == 1


def test_poller_scales_only_deye_hybrid():
    from app.lib.shared_poller import SharedPoller
    raw = parse(load_definition("deye_hybrid"), HYBRID_10K)
    for model, want in (("deye_hybrid", 3850), ("deye_sg04lp3", 385)):
        got = []

        class Client:
            async def read_all(self):
                return dict(raw)

        async def cb(values, error):
            got.append(values["Total Grid Power"])

        async def run():
            p = SharedPoller(1)
            p._model, p._client, p._subscribers = model, Client(), [cb]
            for _ in range(3):
                await p._poll()
        asyncio.run(run())
        assert got[-1] == want, model


def test_device_type_register_picks_hv():
    # 0x0000 = 6 on a SUN-20K-SG01HP3 (forum #36); 2 on a string inverter.
    for hv in (0x0006, 0x0007, 0x0008, 0x0600, 0x0601):
        assert _model_from_device_type(hv) == "deye_sg01hp3", hv
    # Every other family (and an unreadable register) keeps the score method.
    for other in (None, 0, 0x0002, 0x0003, 0x0004, 0x0005, 0x0500):
        assert _model_from_device_type(other) is None, other


def test_debug_logging_is_scoped_per_logger():
    # Per-device "Debug logging": only polls tagged with an enabled scope show
    # DEBUG lines; warnings always pass. Two pollers run interleaved.
    import asyncio
    import io
    import logging
    from app.lib import debug
    debug.install()
    handler = next(h for h in logging.getLogger("app").handlers
                   if any(isinstance(f, debug._ScopeFilter) for f in h.filters))
    buf = io.StringIO()
    handler.setStream(buf)
    log = logging.getLogger("app.lib.v5_transport")

    async def poll(serial):
        debug.scope.set(serial)
        await asyncio.sleep(0)
        log.debug("read from %s", serial)
        log.warning("timeout on %s", serial)

    async def main():
        await asyncio.gather(poll("111"), poll("222"))

    debug.set_enabled("111", True)
    asyncio.run(main())
    debug.set_enabled("111", False)
    out = buf.getvalue()
    assert "read from 111" in out and "read from 222" not in out, out
    assert "timeout on 111" in out and "timeout on 222" in out, out


def test_sofar_sensor_names_map_to_capabilities():
    caps = get_sensor_capability_map([i for g in load_definition("sofar_g3_hybrid")["parameters"]
                                      for i in g["items"]])
    assert caps["Battery Power"] == "measure_power.battery"
    assert caps["Battery SOC"] == "measure_battery"
    assert caps["Total Grid Power"] == "measure_power.grid"
    assert caps["Total Load Power"] == "measure_power.load"
    assert caps["Daily Production"] == "meter_power.today"


def test_pairing_plan():
    for model in [*DEYE_MODELS, *SOFAR_MODELS]:
        for advanced in (False, True):
            plan = plan_device_capabilities(model, {}, advanced)
            hybrid = "battery" in plan
            assert hybrid == ("grid_meter" in plan), model
            if not hybrid:
                continue
            batt = plan["battery"]
            assert {"measure_power", "measure_power.battery_charging",
                    "measure_power.battery_discharging", "battery_charging_state"} <= set(batt["caps"]), model
            assert "measure_power.battery" not in batt["caps"], model
            assert batt["opts"]["measure_power"]["uiComponent"] is None, model
            assert "meter_power.exported" in plan["grid_meter"]["caps"], model
    assert "battery" in plan_device_capabilities("deye_sg04lp3", {}, True)
    assert "battery" not in plan_device_capabilities("deye_string", {}, True)
    # Restore uses advanced=False for strings: no CT-dependent load/grid values.
    string_default = plan_device_capabilities("deye_string", {}, False)["inverter"]["caps"]
    assert "measure_power.load" not in string_default and "measure_power.grid" not in string_default
    # Unwired PV3 (reads 0) is left out; without values nothing is filtered.
    assert "measure_power.pv3" not in plan_device_capabilities(
        "sofar_g3_hybrid", {"PV3 Power": 0, "PV1 Power": 100}, True)["inverter"]["caps"]


def _fake_deye_device(model="deye_string", setting=None, store=None, homey_tz="UTC"):
    from app.drivers.deye import device as device_mod

    class FakeDevice(device_mod.DeyeDevice):
        def __init__(self):
            self.settings = {"model": model, "resetDailyMidnight": setting}
            self.caps = {"meter_power.today": 45.5, "meter_power.today_load": 3.0,
                         "meter_power": 72835.3}
            self.store = dict(store or {})
            # homey 0.0.11 reports "UTC" whatever the Homey is set to (lib/local_time.py)
            self.homey = types.SimpleNamespace(
                clock=types.SimpleNamespace(get_timezone=lambda: homey_tz),
                geolocation=types.SimpleNamespace(get_longitude=lambda: -42.6984))
            self._sensor_cap_map = {"Today Production": "meter_power.today",
                                    "Today Load Consumption": "meter_power.today_load"}
        def get_store(self):
            return self.store
        async def set_store_value(self, key, value):
            self.store[key] = value
        def get_setting(self, key):
            return self.settings.get(key)
        def has_capability(self, cap):
            return cap in self.caps
        async def _set(self, cap, value):
            self.caps[cap] = value
        def log(self, *args):
            self.logs.append(" ".join(map(str, args)))
    dev = FakeDevice()
    dev.logs = []
    return dev


def _at(utc: str):
    """Freeze lib/local_time.py's clock at a UTC instant (São Paulo is UTC-3)."""
    from app.lib import local_time
    instant = datetime.datetime.fromisoformat(utc).replace(tzinfo=datetime.UTC)

    class Frozen(datetime.datetime):
        @classmethod
        def now(cls, tz=None):
            return instant.astimezone(tz) if tz else instant
    local_time.datetime = Frozen


def test_local_time_sources():
    from app.lib.local_time import local_date, resolve_tz
    now = datetime.datetime(2026, 11, 24, 0, 1, tzinfo=datetime.UTC)  # field log: 21:01 local
    tz, how = resolve_tz("America/Sao_Paulo", None, -42.7)
    assert local_date(tz, now) == "2026-11-23" and how == "Homey time zone America/Sao_Paulo"
    # The SDK default: a stored zone wins, else the longitude (-42.7 / 15 -> UTC-3).
    tz, how = resolve_tz("UTC", "America/Sao_Paulo", -42.7)
    assert local_date(tz, now) == "2026-11-23" and how.startswith("stored")
    tz, how = resolve_tz("UTC", None, -42.7)
    assert local_date(tz, now) == "2026-11-23" and how.startswith("UTC-3 from longitude")
    # A stored zone far from the longitude is from before the Homey moved; Spain's
    # political +1/+2 near Greenwich is kept.
    assert resolve_tz("UTC", "Asia/Tokyo", -42.7)[1].startswith("UTC-3 from longitude")
    assert resolve_tz("UTC", "Europe/Madrid", -3.7)[1].startswith("stored")
    # Near Greenwich (or no location / a bad name) "UTC" is taken as is.
    for args in (("UTC", None, 4.9), ("UTC", None, None), ("Not/AZone", "Etc/GMT", None)):
        assert resolve_tz(*args)[1].startswith("UTC (Homey reports")
    assert resolve_tz(None, None, 139.7)[1].startswith("UTC+9")


def test_homey_time_zone_is_remembered():
    dev = _fake_deye_device(homey_tz="America/Sao_Paulo")
    asyncio.run(dev._local_date())
    assert dev.store["homeyTimezone"] == "America/Sao_Paulo"
    assert dev.logs == ["daily reset uses Homey time zone America/Sao_Paulo"]
    # After a restart the SDK says "UTC" again: the stored zone is used.
    dev = _fake_deye_device(store=dev.store)
    asyncio.run(dev._local_date())
    assert dev.logs == ["daily reset uses stored time zone America/Sao_Paulo (Homey reports UTC)"]
    # A failing store write doesn't cost the date.
    dev = _fake_deye_device(homey_tz="America/Sao_Paulo")
    async def broken(key, value):
        raise RuntimeError("store busy")
    dev.set_store_value = broken
    assert asyncio.run(dev._local_date()) is not None


def test_daily_counters_reset_at_local_midnight():
    from app.lib import local_time
    real_datetime = local_time.datetime
    try:
        dev = _fake_deye_device()
        _at("2026-11-23T02:30")                  # 23:30 local on the 22nd
        asyncio.run(dev._maybe_reset_daily())   # first run: only remembers the date
        assert dev.caps["meter_power.today"] == 45.5 and dev.store["dailyLocalDate"] == "2026-11-22"
        _at("2026-11-23T02:59")                  # 00:00 UTC passed, still the 22nd locally
        asyncio.run(dev._maybe_reset_daily())
        assert dev.caps["meter_power.today"] == 45.5 and not dev._daily_stale
        _at("2026-11-23T03:01")                  # 00:01 local: reset
        asyncio.run(dev._maybe_reset_daily())
        assert dev.caps == {"meter_power.today": 0, "meter_power.today_load": 0,
                            "meter_power": 72835.3}
        assert dev.store == {"dailyLocalDate": "2026-11-23", "dailyStale": True}
        # No longitude setting: Homey's location is used, and the log names the source.
        assert dev._longitude() == -42.6984
        assert dev.logs[-1] == ("daily energy reset at local midnight, UTC-3 from longitude "
                                "-42.7 (Homey reports UTC) — waiting for production")

        # App restart at 03:00, after the reset: the hold survives.
        dev = _fake_deye_device(store=dev.store)
        dev.caps["meter_power.today"] = 0
        _at("2026-11-23T06:00")
        asyncio.run(dev._maybe_reset_daily())
        assert dev._daily_stale
        # 07:57 wake-up with yesterday's 45.5 kWh at 0 W: still held.
        values = {"Today Production": 45.5, "Today Load Consumption": 3.0}
        dev._last_power_w = 0.0
        asyncio.run(dev._release_daily_hold(values))
        assert dev._daily_stale and dev.caps["meter_power.today"] == 0
        # 08:03 producing 84 W, inverter zeroed its counter: released and written.
        dev._last_power_w = 84.0
        asyncio.run(dev._release_daily_hold({"Today Production": 0.0, "Today Load Consumption": 0.0}))
        assert not dev._daily_stale and dev.store["dailyStale"] is False
        assert dev.caps["meter_power.today"] == 0.0

        # App restart before dawn with yesterday's date stored: the reset still happens.
        dev = _fake_deye_device(store={"dailyLocalDate": "2026-11-22", "dailyStale": False})
        asyncio.run(dev._maybe_reset_daily())
        assert dev.caps["meter_power.today"] == 0 and dev._daily_stale

        # Setting off, or a hybrid (resets on its own clock): untouched.
        for dev in (_fake_deye_device(setting=False, store={"dailyLocalDate": "2026-11-22"}),
                    _fake_deye_device("deye_sg01hp3", store={"dailyLocalDate": "2026-11-22"})):
            asyncio.run(dev._maybe_reset_daily())
            assert dev.caps["meter_power.today"] == 45.5 and not dev._daily_stale
    finally:
        local_time.datetime = real_datetime


def test_ev_and_grid_phase_sensors_get_their_own_capabilities():
    # Issue #9: per-phase grid power and CT currents must not land on Total Grid Power
    # or the inverter's own L1-L3 current (first sensor per capability wins).
    for model in ("deye_sg01hp3", "deye_sg04lp3"):
        sensors = [s for g in load_definition(model)["parameters"] for s in g["items"]]
        cap = get_sensor_capability_map(sensors)
        assert cap["Total Grid Power"] == "measure_power.grid"
        assert cap["Current L1"] == "measure_current.l1"
        for n in (1, 2, 3):
            assert cap[f"Grid L{n} Power"] == f"measure_power.grid_l{n}"
            assert cap[f"External CT L{n} Current"] == f"measure_current.ct_l{n}"
        assert cap["EV Max Charge Power"] == "measure_power.ev_limit"
        assert cap["EV Charge Mode"] == "ev_charge_mode"
    # SUN-20K-SG01HP3 dump (forum #36): 9 + 0 + 3 W = Total Grid Power 12 W.
    regs = {622: 9, 623: 0, 624: 3, 625: 12, 613: 203, 614: 116, 615: 37, 259: 0x5A01, 260: 10000, 586: 1250}
    v = parse(load_definition("deye_sg01hp3"), regs)
    assert (v["Grid L1 Power"], v["Grid L2 Power"], v["Grid L3 Power"]) == (9, 0, 3)
    assert round(v["External CT L1 Current"], 2) == 2.03
    assert v["EV Max Charge Power"] == 10000 and v["EV Charge Mode"] == 0x5A01
    assert parse(load_definition("deye_sg01hp3"), {622: 0x10000 - 500, 586: 1250})["Grid L1 Power"] == -500
    # A unit without an EV charger may answer 0xFFFF: dropped, not shown as 65535 W.
    v = parse(load_definition("deye_sg01hp3"), {259: 0xFFFF, 260: 0xFFFF, 586: 1250})
    assert "EV Max Charge Power" not in v and "EV Charge Mode" not in v


def test_grid_phase_and_ev_caps_are_advanced():
    basic = plan_device_capabilities("deye_sg01hp3", None, advanced=False)
    full = plan_device_capabilities("deye_sg01hp3", None, advanced=True)
    phase = {f"measure_power.grid_l{n}" for n in (1, 2, 3)} | {f"measure_current.ct_l{n}" for n in (1, 2, 3)}
    ev = {"measure_power.ev_limit", "ev_charge_mode"}
    assert not (phase | ev) & set(basic["grid_meter"]["caps"] + basic["inverter"]["caps"])
    assert phase <= set(full["grid_meter"]["caps"]) and not phase & set(full["inverter"]["caps"])
    assert ev <= set(full["inverter"]["caps"])
    assert full["grid_meter"]["opts"]["measure_power.grid_l1"]["title"]["en"] == "Grid L1 Power"
    # Models without these registers are unchanged.
    for model in ("deye_string", "deye_hybrid", "deye_micro"):
        caps = {c for d in plan_device_capabilities(model, None, advanced=True).values() for c in d["caps"]}
        assert not (phase | ev) & caps, model


def test_optional_request_never_fails_the_poll():
    # 259-260 (EV charger) may be missing on some units: one try per poll, the rest
    # of the poll goes on, and after 3 failures in a row it's tried every 10 polls —
    # not abandoned for good (1.4.21 froze EV Charge Limit after a busy-stick night).
    from app.lib import solarman_client as sc
    calls = []
    answers = {"259": False}

    class Client(sc.SolarmanClient):
        async def _connect(self):
            self._modbus = object()
        async def _disconnect(self):
            self._modbus = None
        async def _send_request(self, params, start, end, fc):
            calls.append(start)
            if start == 259 and not answers["259"]:
                raise TimeoutError("no answer")
            params.parse([0] * (end - start + 1), start, end - start + 1)

    c = Client("h", 4242)
    c._parameter_definition = {"requests": [
        {"start": 259, "end": 260, "mb_functioncode": 3, "optional": True},
        {"start": 625, "end": 625, "mb_functioncode": 3}],
        "parameters": [{"group": "g", "items": [
            {"name": "Total Grid Power", "rule": 2, "scale": 1, "registers": [625]}]}]}
    for _ in range(5):
        assert "Total Grid Power" in asyncio.run(c.read_all())
    assert calls.count(259) == sc.OPTIONAL_MAX_FAILURES and calls.count(625) == 5
    # Polls 4-12 skip it; poll 13 tries again (still failing), poll 23 again — answers.
    for _ in range(8):
        asyncio.run(c.read_all())
    assert calls.count(259) == sc.OPTIONAL_MAX_FAILURES + 1
    answers["259"] = True
    for _ in range(10):
        asyncio.run(c.read_all())
    assert calls.count(259) == sc.OPTIONAL_MAX_FAILURES + 2
    asyncio.run(c.read_all())                   # back to every poll
    assert calls.count(259) == sc.OPTIONAL_MAX_FAILURES + 3
    sc._optional_failures.clear()
    sc._optional_skipped.clear()


def test_three_phase_ac_output_is_the_total():
    # Before 1.4.22 AC Output Power took Inverter L1 Power (first match). Stemacone's
    # SUN-20K-SG01HP3 dump: 633-635 = 1369 / 105 / 131 W, 636 = 1605 W.
    from app.drivers.deye.device import _with_phase_total
    for model in ("deye_sg01hp3", "deye_sg04lp3"):
        sensors = [s for g in load_definition(model)["parameters"] for s in g["items"]]
        cap = get_sensor_capability_map(sensors)
        assert cap["Inverter Power"] == "measure_power"
        for n in (1, 2, 3):
            assert cap[f"Inverter L{n} Power"] == f"measure_power.inverter_l{n}"
    regs = {633: 1369, 634: 105, 635: 131, 636: 1605, 586: 1250}
    v = parse(load_definition("deye_sg01hp3"), regs)
    assert v["Inverter Power"] == 1605 == _with_phase_total(v)["Inverter Power"]
    # Signed: a phase taking power in reads negative.
    assert parse(load_definition("deye_sg01hp3"), {633: 0x10000 - 800, 586: 1250})["Inverter L1 Power"] == -800
    # A 50 kW HV model at 40 kW: 636 alone wraps (16-bit); the phase sum doesn't.
    v = parse(load_definition("deye_sg01hp3"), {633: 13300, 634: 13300, 635: 13400,
                                                 636: 40000 & 0xFFFF, 586: 1250})
    assert v["Inverter Power"] < 0 and _with_phase_total(v)["Inverter Power"] == 40000
    assert _with_phase_total({"Inverter Power": 5}) == {"Inverter Power": 5}
    # Single-phase hybrid keeps its AC Output Power source (no dump to confirm 175 yet).
    hybrid = get_sensor_capability_map(
        [s for g in load_definition("deye_hybrid")["parameters"] for s in g["items"]])
    assert [k for k, c in hybrid.items() if c == "measure_power"] == ["Inverter Output L1 Power"]
    plan = plan_device_capabilities("deye_sg01hp3", None, advanced=False)["inverter"]["caps"]
    assert "measure_power" in plan and not any(c.startswith("measure_power.inverter_l") for c in plan)


def test_grid_lost_from_phase_voltages():
    # Issue #10, SUN-20K-SG01HP3 grid cut: 89 reads 0xFFFF, voltages went to 0 V at the
    # first poll after the cut and back to ~235 V right after the breaker went on.
    from app.drivers.deye.device import _grid_available_from
    v = parse(load_definition("deye_sg01hp3"), {598: 2350, 599: 2340, 600: 2360, 586: 1250})
    assert _grid_available_from(v, True) is True
    cut = {"Grid Voltage L1": 0, "Grid Voltage L2": 0, "Grid Voltage L3": 0}
    assert _grid_available_from(cut, True) is False
    # One phase gone isn't a cut; sagging between the thresholds changes nothing.
    assert _grid_available_from({**cut, "Grid Voltage L2": 231}, True) is True
    sag = {"Grid Voltage L1": 150, "Grid Voltage L2": 140, "Grid Voltage L3": 120}
    assert _grid_available_from(sag, False) is False and _grid_available_from(sag, True) is True
    # Single-phase hybrid keeps its status register; models with neither: no trigger.
    assert _grid_available_from({"Grid-connected Status": "Off-Grid", **v}, True) is False
    assert _grid_available_from({"Grid Voltage L1": 0}, True) is None
    assert _grid_available_from(cut, True, use_voltage=False) is None   # e.g. SOFAR


def test_v5_skips_replies_to_other_clients():
    # Issue #9 diagnostics: "V5 sequence mismatch: got 215 expected 1" — the stick
    # hands our connection a reply meant for another client. Skip it, don't fail.
    import struct
    from app.lib import v5_transport as v5

    def reply(seq, regs, ctrl=0x1510):
        data = b"".join(struct.pack(">H", r) for r in regs)
        rtu = bytes([1, 3, len(data)]) + data
        rtu += struct.pack("<H", v5._crc16_modbus(rtu))
        payload = bytes([0x02]) + bytes(13) + rtu
        f = bytearray([0xA5]) + struct.pack("<H", len(payload)) + struct.pack("<H", ctrl)
        f += struct.pack("<H", seq) + struct.pack("<I", 3106024709) + payload + bytearray(2)
        f[-2] = v5._v5_checksum(f)
        f[-1] = 0x15
        return bytes(f)

    class Writer:
        def write(self, data):
            pass
        async def drain(self):
            pass

    async def run():
        t = v5.V5Transport("h", 3106024709)
        t._seq = 0                                  # next request is seq 1
        t._reader = asyncio.StreamReader()
        t._writer = Writer()
        t._reader.feed_data(reply(215, [9, 9]) + reply(7, [0], ctrl=0x4710)
                            + reply(1, [333, 336]))
        return await t.read_holding_registers(622, 2)
    assert asyncio.run(run()) == [333, 336]

    # Issue #11: another client's reply that carries our sequence number by chance.
    def rtu(*b):
        r = bytes(b)
        return r + struct.pack("<H", v5._crc16_modbus(r))

    def raw(seq, modbus):
        f = bytearray(reply(seq, []))
        f[25:-2] = modbus
        f[1:3] = struct.pack("<H", len(f) - 13)
        f[-2] = v5._v5_checksum(f)
        return bytes(f)

    async def ask(frames, **kw):
        t = v5.V5Transport("h", 1, timeout=0.05, **kw)
        t._seq = 0
        t._reader = asyncio.StreamReader()
        t._writer = Writer()
        t._reader.feed_data(b"".join(frames))
        return await t.read_holding_registers(622, 3)
    ours = reply(1, [333, 336, 339])
    too_long = reply(1, [9] * 120)
    wrong_slave = raw(1, rtu(2, 3, 6, 0, 9, 0, 9, 0, 9))
    wrong_fc = raw(1, rtu(1, 4, 6, 0, 9, 0, 9, 0, 9))
    for stray in (too_long, wrong_slave, wrong_fc):
        assert asyncio.run(ask([stray, ours])) == [333, 336, 339]
    # A shorter reply: a real partial answer on some loggers, a stray on others.
    short = reply(1, [244, 6286])
    assert asyncio.run(ask([short, ours])) == [244, 6286]
    assert asyncio.run(ask([short, ours], exact_replies=True)) == [333, 336, 339]
    # An exception reply is still reported at once, not waited out.
    try:
        asyncio.run(ask([raw(1, rtu(1, 0x83, 2)), ours], exact_replies=True))
        raise AssertionError("no error")
    except ValueError as e:
        assert "exception" in str(e)
    # The profile decides.
    assert load_definition("deye_sg01hp3").get("exact_replies") is True
    assert "exact_replies" not in load_definition("deye_sg04lp3")
    # The start sequence is random, so two connections rarely share numbers.
    assert len({v5.V5Transport("h", 1)._seq for _ in range(20)}) > 1


def test_month_energy():
    from app.lib.solar_summary import MonthEnergy
    m = MonthEnergy()
    assert not m.update("2026-12-24", None, 3) and m.value(None) is None   # no reading yet
    assert m.update("2026-12-24", 1000, 4) and m.value(1000) == 4          # first run: today counts
    assert not m.update("2026-12-31", 1050, 1) and m.value(1050) == 54
    assert m.update("2027-01-01", 1050, 0) and m.value(1050) == 0          # new month
    assert m.previous is None                                              # December was partial
    m = MonthEnergy(m.as_dict())                                           # app restart
    assert not m.update("2027-01-31", 1300, 2) and m.value(1300) == 250
    assert m.update("2027-02-01", 1300, 0) and m.previous == 250           # January was complete
    assert not m.update(None, 1310, 0) and m.value(1310) == 10             # no date: keep counting
    for _ in range(4):                                                     # bad low readings
        assert not m.update("2027-02-02", 5, 0) and m.value(5) == 0
    assert not m.update("2027-02-02", 1320, 0) and m.value(1320) == 20
    for _ in range(5):                                                     # real reset
        m.update("2027-02-03", 5, 0)
    assert m.value(8) == 3
    assert m.update("2027-03-01", 40, 0) and m.previous is None            # February was not complete
    assert m.update("2027-05-01", 90, 0) and m.previous is None            # a month was missed
    m = MonthEnergy({"month": "2027-12", "start": 10})
    assert m.update("2028-01-01", 60, 0) and m.previous == 50              # change of year


def test_solar_totals():
    from app.lib.solar_summary import solar_totals

    class Dev:
        def __init__(self, id, power, today, life, month, available=True):
            self.id, self.month, self.available = id, month, available
            self.caps = {"measure_power": power, "meter_power.today": today, "meter_power": life}

        def get_id(self):
            return self.id

        def get_available(self):
            return self.available

        def has_capability(self, cap):
            return cap in self.caps

        def get_capability_value(self, cap):
            return self.caps[cap]

        def month_energy(self):
            return self.month

    a = Dev("a", 1295, 1.75, 6785.5, (100, None))
    b = Dev("b", 1296, 1.5, 7206.25, (50, 200))
    off = Dev("off", 900, 1.5, 100, (None, None), available=False)
    assert solar_totals([]) is None and solar_totals([a], "gone") is None
    assert solar_totals([a, b]) == {"power": 2591, "today": 3.25, "month": 150, "last_month": 200, "total": 13991.75}
    assert solar_totals([a, b], "b")["power"] == 1296                      # only the chosen one
    assert solar_totals([a, b, off], "a,off") == {
        "power": 1295, "today": 3.25, "month": 100, "last_month": None, "total": 6885.5}  # stale power left out
    assert solar_totals([off])["power"] is None


def test_month_starts_with_the_last_reading_of_the_old_month():
    from app.lib import local_time
    real_datetime = local_time.datetime
    try:
        dev = _fake_deye_device()
        dev.get_capability_value = lambda cap: dev.caps[cap]
        _at("2026-12-31T20:00")
        asyncio.run(dev._update_month())
        assert dev.store["energyMonth"]["month"] == "2026-12" and round(dev.month_energy()[0], 3) == 45.5
        _at("2027-01-01T02:59")                          # still December in Sao Paulo
        asyncio.run(dev._update_month())
        assert dev.store["energyMonth"]["month"] == "2026-12"
        _at("2027-01-01T03:01")
        asyncio.run(dev._update_month())
        assert dev.store["energyMonth"]["month"] == "2027-01" and dev.month_energy() == (0, None)
    finally:
        local_time.datetime = real_datetime


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
        print(f"ok  {t.__name__}")
    print(f"{len(tests)} passed")
