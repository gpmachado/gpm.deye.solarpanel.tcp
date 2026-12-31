# Deye Inverter (Local) for Homey

Local integration for Deye solar inverters using the SolarmanV5 protocol over TCP. No cloud account required.

## Why this app

The existing Deye app for Homey ([com.heszi.deye](https://github.com/heszegi/com.heszi.deye)) uses the Deye/Solarman cloud API. This app communicates directly with the Wi-Fi data logger stick on your local network via TCP port 8899, giving you:

- 60 s polling with no cloud latency
- No dependency on external servers or internet connectivity
- No account or credentials beyond your local network
- Read-only monitoring — no Modbus writes, no inverter control

## Supported models

| Model ID | Inverter family | Type | Status |
|---|---|---|---|
| `deye_string` | SUN-xK string (2 or 4 MPPT, single-phase) | String | ✅ Tested |
| `deye_micro` | SUN-M / SUN2000G3 microinverter (4 MPPT) | Microinverter | ⚠️ Untested |
| `deye_micro_2mppt` | SUN600G3 / SUN800G3 / SUN1000G3 microinverter (2 MPPT) | Microinverter | ⚠️ Untested |
| `deye_hybrid` | SUN-xK-SG0xLP1 / SG0xHP (single-phase hybrid) | Hybrid + Battery | ✅ Tested (Sun-5k-SG01HP3-EU-AM2) |
| `deye_sg04lp3` | SUN-…K-SG04LP3 and SUN-…K-SG05LP3 (3-phase hybrid, low-voltage battery) | 3-phase Hybrid | ⚠️ Untested. SG05LP3 uses the same registers according to [deye-modbus-ha](https://github.com/Developer089/deye-modbus-ha); PV1 and PV2 only |
| `deye_sg01hp3` | SUN-5…25K-SG01HP3-EU-AM2 (3-phase hybrid, high-voltage battery) | 3-phase Hybrid HV | ✅ Tested (SUN-20K-SG01HP3-EU-AM2) — auto-detected from register 0x0000 (device type 6/7/8). Same registers as SG04LP3; PV/battery power ×10 and battery voltage ×0.1 (davidrapan/ha-solarman `deye_p3.yaml`) |
| `sofar_g3_hybrid` | SOFAR ESI-T1 / HYD 5-20KTL-3PH (G3 protocol, LSW3 logger) | 3-phase Hybrid | 🧪 Beta — separate **SOFAR Inverter** driver, no auto-detection (verified on an ESI-12K-T1) |

Register definitions are adapted from [home_assistant_solarman](https://github.com/StephanJoubert/home_assistant_solarman) (Apache-2.0). The SOFAR G3 map also follows SOFARSOLAR's Modbus-G3 protocol V1.42.

> **Note on MW4C loggers:** Some newer Deye logger sticks ship with MW4C firmware instead of the standard LSW3. The SolarmanV5 protocol does not work reliably with MW4C firmware. If your logger does not respond after pairing, check the firmware version on the logger's status page (`http://<logger-ip>/status.html`).

## Device architecture

The app creates one, two, or three Homey devices per inverter depending on the model:

| Device | Class | Created for |
|---|---|---|
| Inverter | `solarpanel` | All models |
| Battery | `battery` | Hybrid models only |
| Grid Meter | `sensor` (cumulative) | Hybrid models only |

String and micro inverters show grid power directly on the main inverter tile. Hybrid models split the data across three tiles so the Homey Energy Dashboard can track solar production, battery charge/discharge, and grid import/export independently.

## Pairing

1. Open the Homey app → Add device → Deye Inverter
2. Leave the IP field blank for automatic UDP discovery, or enter the logger IP manually
3. The app broadcasts a UDP discovery packet on port 48899 and detects all loggers on the LAN
4. Once connected, the app probes the inverter registers to auto-detect the model
5. The detected model is shown for confirmation before the device is added

If auto-discovery fails (different network segment), enter the IP address of the logger. The serial number is read automatically from the logger's status page or via UDP. As a last resort, enter it manually — it is printed on the sticker on the logger stick.

## Architecture

```
app.py                          Homey app entry point, flow card handlers
lib/
  v5_transport.py               SolarmanV5 framing over raw TCP (built-in, no external library)
  solarman_client.py            Async client — loads register definition, drives v5_transport
  shared_poller.py              One TCP connection shared across all devices per logger serial
  hybrid_units.py               Detects single-phase hybrids that report in 10 W / 0.1 A
  parser.py                     Register value decoder (rules 1–10, adapted from ha-solarman)
  capability_map.py             Maps sensor names to Homey capability IDs
drivers/
  deye/
    driver.py                   Pairing flow: UDP discovery, model auto-detection
    device.py                   Polling loop, night mode (astral), daily reset, capability updates
inverter_definitions/
  deye_string.json              Register map for string inverter (2/4 MPPT)
  deye_micro.json               Register map for microinverter
  deye_hybrid.json              Register map for single-phase hybrid
  deye_sg04lp3.json             Register map for 3-phase hybrids SG04LP3 / SG05LP3
  deye_sg01hp3.json             Register map for 3-phase HV hybrid SG01HP3
  sofar_g3_hybrid.json          Register map for SOFAR G3 3-phase hybrid (ESI-T1 / HYD-3PH)
```

## Model auto-detection

The driver first reads register 0x0000 (device type): the high-voltage 3-phase types (6/7/8) select `deye_sg01hp3` directly. Otherwise it reads the register sets of each Deye model and scores each one based on plausible values returned. The model with the highest score is selected. The user can override the detected model in the confirmation step before adding the device.

SOFAR inverters have their own **SOFAR Inverter** driver (add device → SOFAR Inverter) and are never auto-detected: SOFAR uses a different register map, and probing it with Deye maps returns plausible-looking but wrong values. The Deye driver only auto-detects between Deye models.

## Night behaviour

The device uses the [astral](https://astral.readthedocs.io/) library with the Homey geolocation to calculate local sunrise and sunset. Outside the solar window (plus a 30-minute buffer), a logger that doesn't answer is expected (not an error) and instantaneous capabilities are zeroed. Energy counters (lifetime production) are preserved.

String/micro inverters only reset their daily counters when they wake up, so overnight they would show yesterday's totals. With the **Reset daily energy at midnight** setting (on by default), the daily values go to 0 at local midnight and stay 0 until production exceeds 5 W, ignoring the inverter's stale values meanwhile. Hybrid inverters stay on all night and reset on their own clock. The Homey Python SDK (homey 0.0.11) reports UTC as the time zone after every start, so local midnight comes from Homey's time zone when it is reported, else from the longitude (whole-hour offset: exact without daylight saving, 1–2 h off with it or in political time zones — still the middle of the night) — the device log says which one is used.

String and micro inverters: the Solarman logger loses power when the inverter shuts down at night. This is expected behaviour — no warning triangle is shown, the tile stays clean with 0 W.

Hybrid inverters: the battery and grid meter devices keep polling 24/7. Only the inverter tile backs off at night.

## Register parsing

Register definitions follow the [ha-solarman](https://github.com/StephanJoubert/home_assistant_solarman) rule numbering:

| Rule | Type |
|---|---|
| 1, 3 | Unsigned integer (1 or 2 registers, lo-first) |
| 2, 4 | Signed integer |
| 5 | ASCII string |
| 6 | Hex bit array |
| 7 | Version string (nibble-encoded) |
| 8 | DateTime |
| 9 | Time |
| 10 | Raw |

Formula: `value = (raw - offset) * scale`

Temperature registers use `offset: 1000, scale: 0.1` — raw 1261 → 26.1 °C. A `validation: {min: -20}` guard filters the −100 °C reading that occurs when the inverter is off and the temperature sensor returns 0.

## Requirements

- Homey Pro with Python runtime (firmware 13+)
- Solarman Wi-Fi logger stick with **LSW3** firmware (LSW3_15_FFFF or similar)
- TCP port 8899 reachable from Homey
- UDP port 48899 reachable for auto-discovery (same network segment)

## Fault/Alarm Detail

The `deye_hybrid`, `deye_sg04lp3` and `deye_string` models expose a Fault/Alarm Detail capability that decodes the inverter's raw Alert register (bit-level alarm/fault flags) into readable text instead of just an on/off alarm flag. Added automatically to existing paired devices, no re-pairing needed.

Three flow cards are built on top of it:

- **Fault/alarm detected** (trigger) — fires once when a new fault/alarm becomes active
- **Fault/alarm is active** (condition)
- **Fault is ...** (condition) — autocomplete list filtered to what's possible on the selected device's model (e.g. battery faults are hidden for string/micro inverters)

See [docs/sources.md](docs/sources.md) for where the fault/alarm bit meanings come from.

## Tested hardware

- Inverter: Deye SUN-9K-G03 (single-phase string, 2 MPPT)
- Inverter: Deye Sun-5k-SG01HP3-EU-AM2 (single-phase hybrid)
- Logger: Solarman Wi-Fi stick LSW3 (firmware LSW3_15_FFFF_1.0.9E)
- Logger: Solarman Wi-Fi stick LSW5 (firmware LSW5_32_5406_SS_04_00.00.00.11)
- Homey Pro (Early 2023)

## Credits

- Register definitions from [home_assistant_solarman](https://github.com/StephanJoubert/home_assistant_solarman) by Stephan Joubert (Apache-2.0) — see `THIRD_PARTY_NOTICES.txt`
- Inspired by [com.heszi.deye](https://github.com/heszegi/com.heszi.deye) by Andras Heszegi

## License

MIT
