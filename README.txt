Monitor your Deye solar inverter directly on your local network — no cloud account, no internet dependency.

This app talks to the Solarman Wi-Fi data logger stick using the SolarmanV5 protocol over TCP port 8899, reading your inverter every 60 seconds (adjustable).

SUPPORTED MODELS
- Deye Microinverter 2 MPPT (SUN600G3 / SUN800G3 / SUN1000G3)
- Deye Microinverter 4 MPPT (SUN2000G3)
- Deye String Inverter (single-phase, 2 or 4 MPPT)
- Deye Hybrid Inverter with battery (single-phase)
- Deye Hybrid Inverter 3-phase SG04LP3 (SUN-8K / SUN-10K / SUN-12K-SG04LP3-EU)
- Deye Hybrid Inverter 3-phase high-voltage SG01HP3 (SUN-5K to SUN-25K-SG01HP3-EU)
- SOFAR G3 Hybrid 3-phase (ESI-T1 / HYD-3PH), beta, via the separate SOFAR Inverter driver

REQUIREMENTS
- Homey Pro (firmware 13.0 or later)
- Solarman Wi-Fi data logger stick connected to your local network
- TCP port 8899 reachable from Homey (no firewall blocking)

AVAILABLE DATA
Depending on inverter model:
- Real-time AC output power (W)
- PV string power, voltage and current (PV1–PV4)
- Grid voltage, current and frequency
- Inverter temperature
- Daily and total production (kWh)
- Battery charge and discharge power, voltage, current and state of charge (hybrid models)
- Grid import / export power and energy (hybrid models)
- Load power consumption (hybrid models)
- Fault / Alarm state

HOMEY ENERGY
Fully integrated with Homey Energy. Hybrid inverters get three devices — inverter, battery and grid meter — so solar production, battery charge/discharge and grid import/export each show up correctly in the Energy dashboard.

FLOWS
Triggers for solar production started/stopped, battery charging/discharging, grid import/export, grid lost/restored, new faults, logger offline/online and every data update, plus conditions for faults, battery level and charging, grid export and production.

PAIRING
1. Open Homey and add a new device (Deye Inverter, or SOFAR Inverter for SOFAR)
2. Leave the IP field empty to auto-discover loggers on your network, or enter the IP manually
3. The logger serial number is detected automatically (or enter it from the sticker)
4. The inverter model is detected automatically — confirm or change it
5. Capabilities are configured automatically for your model

NOTES
- Local communication only — no Deye cloud or SolarmanCloud required. The Solarman app and cloud keep working alongside.
- Auto-discovery uses UDP broadcast on port 48899 (Solarman discovery protocol).
- String and micro inverters switch off at night: that is expected, not shown as an error, and the daily values can reset at midnight.
- Inverter definitions based on the home_assistant_solarman open-source project.
