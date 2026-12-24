"""
Data for the Solar Summary widget: energy of this and last month and the totals of
the chosen devices. Reads only what the devices already show — no new capability,
so Homey Energy is not affected.

Kept identical in the Deye and Hoymiles apps.
"""

from collections.abc import Iterable
from typing import Any

# A lifetime below the month's start on this many updates in a row is a real reset
# (inverter replaced); fewer is a bad reading, and must not move the start.
_RESET_UPDATES = 5


def _next_month(month: str) -> str:
    year, number = map(int, month.split("-"))
    return f"{year + number // 12}-{number % 12 + 1:02d}"


class MonthEnergy:
    """Energy since the 1st of the month: lifetime now minus lifetime at the start."""

    def __init__(self, stored: dict[str, Any] | None = None) -> None:
        self.month: str | None = (stored or {}).get("month")
        self.start: float | None = (stored or {}).get("start")
        self.partial: bool = (stored or {}).get("partial", False)  # start isn't the 1st of the month
        self.previous: float | None = (stored or {}).get("previous")  # last month, when complete
        self._lower = 0

    def update(self, date: str | None, lifetime: float | None, today: float | None) -> bool:
        """True when month or start changed and must be stored. Call it before a poll
        writes new values: at the change of month, `lifetime` is then still last month's."""
        if not date or not lifetime:
            return False
        month = date[:7]
        if self.start is None:
            # First run: only today's part of the month is known.
            self.start = lifetime - (today or 0)
            self.partial = month + "-01" != date
        elif month != self.month:
            complete = not self.partial and month == _next_month(self.month) and lifetime >= self.start
            self.previous = lifetime - self.start if complete else None
            self.start = lifetime
            self.partial = False
        elif lifetime < self.start:
            self._lower += 1
            if self._lower < _RESET_UPDATES:
                return False
            self.start = lifetime
            self.partial = True
        else:
            self._lower = 0
            return False
        self.month = month
        self._lower = 0
        return True

    def value(self, lifetime: float | None) -> float | None:
        if self.start is None or lifetime is None:
            return None
        return max(lifetime - self.start, 0.0)

    def as_dict(self) -> dict[str, Any]:
        return {"month": self.month, "start": self.start, "partial": self.partial, "previous": self.previous}


def solar_totals(devices: Iterable[Any], device_ids: str = "") -> dict[str, float | None] | None:
    """Sum of the devices in `device_ids` (comma separated), or of all when it is empty.
    None when there is no such device."""
    wanted = {i for i in device_ids.split(",") if i}
    chosen = [d for d in devices if not wanted or d.get_id() in wanted]
    if not chosen:
        return None

    def total(values: list[float | None]) -> float | None:
        known = [v for v in values if v is not None]
        return sum(known) if known else None

    def read(capability: str, sources: list[Any]) -> list[float | None]:
        return [d.get_capability_value(capability) for d in sources if d.has_capability(capability)]

    return {
        # An unreachable device keeps its last power reading, which is no longer true.
        "power": total(read("measure_power", [d for d in chosen if d.get_available()])),
        "today": total(read("meter_power.today", chosen)),
        "month": total([d.month_energy()[0] for d in chosen]),
        "last_month": total([d.month_energy()[1] for d in chosen]),
        "total": total(read("meter_power", chosen)),
    }
