"""Inject DTE Green Button readings into HA long-term statistics.

DTE's feed is hourly for electricity and daily for gas. Reporting only a
cumulative sensor state means the Energy Dashboard sees one jump per poll;
importing each reading into long-term statistics at its own timestamp
restores the native granularity, backfilled from the 13 months of history
the feed carries.

Statistics are integration-owned external series (source ``dte_energy``),
which is the same mechanism HA core documents for provider-sourced data
(Tibber, Octopus, Opower before it). ``async_add_external_statistics``
upserts rows by ``start``, so re-importing an interval is safe; after a
restart we resume from the last imported row and continue its running sum.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, tzinfo
from typing import Any

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.models import (
    StatisticData,
    StatisticMeanType,
    StatisticMetaData,
)
from homeassistant.components.recorder.statistics import (
    async_add_external_statistics,
    get_last_statistics,
)
from homeassistant.const import UnitOfEnergy, UnitOfVolume
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import EnergyConverter, VolumeConverter

from .const import DOMAIN, SERVICE_TYPE_ELECTRIC, SERVICE_TYPE_GAS
from .rates import electric_cost, gas_cost

_LOGGER = logging.getLogger(__name__)

STATS_IDS: dict[str, str] = {
    SERVICE_TYPE_ELECTRIC: f"{DOMAIN}:electric_usage",
    SERVICE_TYPE_GAS: f"{DOMAIN}:gas_usage",
    SERVICE_TYPE_ELECTRIC + "_cost": f"{DOMAIN}:electric_cost",
    SERVICE_TYPE_GAS + "_cost": f"{DOMAIN}:gas_cost",
}

STATS_METADATA: dict[str, StatisticMetaData] = {
    SERVICE_TYPE_ELECTRIC: {
        "has_mean": False,
        "mean_type": StatisticMeanType.NONE,
        "has_sum": True,
        "name": "DTE Electric usage (hourly)",
        "source": DOMAIN,
        "statistic_id": STATS_IDS[SERVICE_TYPE_ELECTRIC],
        "unit_class": EnergyConverter.UNIT_CLASS,
        "unit_of_measurement": UnitOfEnergy.KILO_WATT_HOUR,
    },
    SERVICE_TYPE_GAS: {
        "has_mean": False,
        "mean_type": StatisticMeanType.NONE,
        "has_sum": True,
        "name": "DTE Gas usage (daily)",
        "source": DOMAIN,
        "statistic_id": STATS_IDS[SERVICE_TYPE_GAS],
        "unit_class": VolumeConverter.UNIT_CLASS,
        "unit_of_measurement": UnitOfVolume.CUBIC_FEET,
    },
}

# Home Assistant refuses entity/number price on integration-owned
# statistics and asks for a cost statistic instead, so we price every
# reading ourselves (correct TOU banding per hour) and ship $ series.
COST_METADATA: dict[str, StatisticMetaData] = {
    SERVICE_TYPE_ELECTRIC: {
        "has_mean": False,
        "mean_type": StatisticMeanType.NONE,
        "has_sum": True,
        "name": "DTE Electric cost",
        "source": DOMAIN,
        "statistic_id": STATS_IDS[SERVICE_TYPE_ELECTRIC + "_cost"],
        "unit_class": None,
        "unit_of_measurement": "USD",
    },
    SERVICE_TYPE_GAS: {
        "has_mean": False,
        "mean_type": StatisticMeanType.NONE,
        "has_sum": True,
        "name": "DTE Gas cost",
        "source": DOMAIN,
        "statistic_id": STATS_IDS[SERVICE_TYPE_GAS + "_cost"],
        "unit_class": None,
        "unit_of_measurement": "USD",
    },
}


def _sorted_readings(readings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(readings, key=lambda r: r.get("start_time") or 0)


def build_stat_series(
    readings: list[dict[str, Any]],
    *,
    initial_sum: float = 0.0,
    after: float | None = None,
) -> list[StatisticData]:
    """Build cumulative-sum statistic rows from sorted feed readings.

    Pure function (no HA runtime): each row carries the running total up to
    and including that interval, stamped at the reading's own UTC start so
    the Energy Dashboard renders hourly electric / daily gas bars.

    ``after`` is an epoch-seconds cursor: readings starting at or before it
    are skipped (already imported). ``initial_sum`` continues the running
    total from the last previously imported row.
    """
    stats: list[StatisticData] = []
    running = initial_sum
    for reading in _sorted_readings(readings):
        start_time = reading.get("start_time")
        value = reading.get("value")
        if start_time is None or value is None:
            continue
        if after is not None and start_time <= after:
            continue
        running += value
        stats.append(
            {
                "start": datetime.fromtimestamp(start_time, tz=UTC),
                "sum": round(running, 6),
            }
        )
    return stats


def build_cost_series(
    readings: list[dict[str, Any]],
    *,
    service_type: str,
    tz: tzinfo,
    initial_sum: float = 0.0,
    after: float | None = None,
) -> list[StatisticData]:
    """Build cumulative $-cost rows, pricing each reading at its local time.

    Electric readings are priced with the D1.2 time-of-use table (peak
    window evaluated in the HA timezone); gas at the flat per-ft3 rate.
    """
    stats: list[StatisticData] = []
    running = initial_sum
    for reading in _sorted_readings(readings):
        start_time = reading.get("start_time")
        value = reading.get("value")
        if start_time is None or value is None:
            continue
        if after is not None and start_time <= after:
            continue
        when = datetime.fromtimestamp(start_time, tz=tz)
        if service_type == SERVICE_TYPE_ELECTRIC:
            running += electric_cost(value, when)
        else:
            running += gas_cost(value)
        stats.append(
            {
                "start": datetime.fromtimestamp(start_time, tz=UTC),
                "sum": round(running, 6),
            }
        )
    return stats


async def _import_series(
    hass: HomeAssistant,
    metadata: StatisticMetaData,
    stats: list[StatisticData],
) -> int:
    if not stats:
        return 0
    async_add_external_statistics(hass, metadata, stats)
    _LOGGER.debug(
        "Imported %d statistics rows for %s", len(stats), metadata["statistic_id"]
    )
    return len(stats)


async def _resume_point(
    hass: HomeAssistant, statistic_id: str
) -> tuple[float | None, float]:
    """Return (cursor, running sum) of our last imported row."""
    last = await get_instance(hass).async_add_executor_job(
        get_last_statistics, hass, 1, statistic_id, False, {"sum"}
    )
    if last and last.get(statistic_id):
        row = last[statistic_id][0]
        # StatisticsRow['start'] is an epoch float in core (be tolerant of
        # datetimes too so callers and fakes on either shape work).
        start = row["start"]
        cursor = (
            float(start)
            if isinstance(start, (int, float))
            else start.timestamp()
        )
        return cursor, row.get("sum") or 0.0
    return None, 0.0


async def async_import_service_stats(
    hass: HomeAssistant,
    service_type: str,
    readings: list[dict[str, Any]],
) -> int:
    """Import usage and cost rows for one service into long-term statistics.

    Returns the number of usage rows sent to the recorder (0 when nothing
    new or the recorder component is unavailable). The cost series keeps
    its own resume cursor so either can be cleared and rebuilt alone.
    """
    if "recorder" not in hass.config.components:
        _LOGGER.debug(
            "Recorder not available; skipping DTE %s statistics import",
            service_type,
        )
        return 0

    metadata = STATS_METADATA[service_type]
    after, initial_sum = await _resume_point(hass, metadata["statistic_id"])
    usage = build_stat_series(readings, initial_sum=initial_sum, after=after)
    count = await _import_series(hass, metadata, usage)

    cost_metadata = COST_METADATA[service_type]
    cost_after, cost_sum = await _resume_point(
        hass, cost_metadata["statistic_id"]
    )
    costs = build_cost_series(
        readings,
        service_type=service_type,
        tz=dt_util.get_default_time_zone(),
        initial_sum=cost_sum,
        after=cost_after,
    )
    await _import_series(hass, cost_metadata, costs)
    return count


async def async_import_all_stats(
    hass: HomeAssistant,
    data: dict[str, Any],
) -> dict[str, int]:
    """Import statistics for every service present in coordinator data."""
    imported: dict[str, int] = {}
    for service_type, info in data.items():
        readings = (info or {}).get("readings")
        if not readings:
            continue
        try:
            imported[service_type] = await async_import_service_stats(
                hass, service_type, readings
            )
        except Exception:  # noqa: BLE001 - never break the refresh cycle
            _LOGGER.exception(
                "Failed to import DTE %s statistics", service_type
            )
    return imported
