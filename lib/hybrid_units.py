"""
10x units on some single-phase Deye hybrids (`deye_hybrid`).

Units such as the SUN-10K-SG02LP1-EU-AM3 report grid, CT and load power in 10 W and
battery current in 0.1 A; others (SUN-6K-SG05LP1) use the documented 1 W and 0.01 A.
No register is known to tell them apart, so this compares those readings with ones
whose unit never changes. Method and thresholds adapted from maxbanton/hass-deye-local
(MIT, see THIRD_PARTY_NOTICES.txt); the grid port check is ours.
"""

POWER = "power"
BATTERY_CURRENT = "battery_current"

# Polls in a row that must agree before a unit changes: one poll taken while a load
# switches on can't flip it.
CHECK_POLLS = 3
# Smaller readings can't tell the units apart.
MIN_POWER_W = 500
MIN_CURRENT_A = 5

_SENSORS = {
    POWER: ("Total Grid Power", "Internal CT L1 Power", "Internal CT L2 Power",
            "External CT L1 Power", "External CT L2 Power",
            "Total Load Power", "Load L1 Power", "Load L2 Power"),
    BATTERY_CURRENT: ("Battery Current",),
}


def _power_is_coarse(v: dict) -> bool | None:
    """Grid + inverter output = load, in whichever unit makes it balance. Inverter
    power is always in 1 W."""
    grid, load, inverter = (v.get(k) for k in ("Total Grid Power", "Total Load Power", "Total Power"))
    if grid is None or load is None or inverter is None:
        return None
    # The inverter's own grid port, power against volts x amps: loads wired before the
    # inverter can upset the balance below, but never this one.
    port = abs(v.get("Internal CT L1 Power") or 0)
    port_va = (v.get("Grid Voltage L1") or 0) * abs(v.get("Grid Current L1") or 0)
    if port_va >= MIN_POWER_W and port / port_va > 0.5:
        return False
    if abs(inverter) < MIN_POWER_W:
        return None
    limit = 0.3 * abs(inverter)
    fine = abs(grid + inverter - load) <= limit
    coarse = abs(10 * grid + inverter - 10 * load) <= limit
    return coarse if fine != coarse else None


def _battery_current_is_coarse(v: dict) -> bool | None:
    """Battery current against battery power / voltage, both in fixed units."""
    voltage, power, current = (v.get(k) for k in ("Battery Voltage", "Battery Power", "Battery Current"))
    if not voltage or power is None or current is None or abs(power / voltage) < MIN_CURRENT_A:
        return None
    ratio = current / (power / voltage)
    if 0.07 <= ratio <= 0.14:
        return True
    if 0.7 <= ratio <= 1.4:
        return False
    return None


_CHECKS = {POWER: _power_is_coarse, BATTERY_CURRENT: _battery_current_is_coarse}


class UnitDetector:
    """Keeps what one inverter turned out to use; `coarse` holds the 10x groups."""

    def __init__(self):
        self.coarse: set[str] = set()
        self._votes: dict[str, tuple[bool, int]] = {}

    def restore(self, stored) -> None:
        """Units remembered from before a restart, so the first poll is already right.
        Ignored once this run has readings of its own."""
        if not self._votes:
            self.coarse |= set(stored or ()) & set(_CHECKS)

    def apply(self, values: dict) -> dict:
        """Learn from one poll's values and return them with the 10x ones corrected."""
        for group, check in _CHECKS.items():
            verdict = check(values)
            if verdict is None:
                continue
            last, count = self._votes.get(group, (verdict, 0))
            count = count + 1 if last == verdict else 1
            self._votes[group] = (verdict, count)
            if count >= CHECK_POLLS:
                (self.coarse.add if verdict else self.coarse.discard)(group)
        if not self.coarse:
            return values
        names = {n for group in self.coarse for n in _SENSORS[group]}
        return {k: round(v * 10, 1) if k in names else v for k, v in values.items()}
