from typing import Any, Never

from homey.homey import Homey


async def getSummary(  # noqa: N802 — name must match widget.compose.json key exactly
    *,
    homey: Homey,
    query: dict[str, str],
    params: dict[str, str],
    body: dict[Never, Never],
) -> Any:
    return homey.app.get_solar_totals(query.get("devices", ""))  # type: ignore[attr-defined]


async def logError(  # noqa: N802
    *,
    homey: Homey,
    query: dict[str, str],
    params: dict[str, str],
    body: dict[str, Any],
) -> Any:
    homey.app.log_widget_error("solar-summary", (body or {}).get("message", ""))  # type: ignore[attr-defined]


__all__ = ["getSummary", "logError"]
