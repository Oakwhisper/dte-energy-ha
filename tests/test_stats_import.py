"""Tests for the DTE statistics importer."""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from zoneinfo import ZoneInfo

import pytest

from custom_components.dte_energy import stats_import
from custom_components.dte_energy.const import (
    SERVICE_TYPE_ELECTRIC,
    SERVICE_TYPE_GAS,
)
from custom_components.dte_energy.green_button import parse_green_button
from custom_components.dte_energy.rates import electric_price_per_kwh, gas_cost
from custom_components.dte_energy.stats_import import (
    COST_METADATA,
    STATS_METADATA,
    async_import_all_stats,
    async_import_service_stats,
    build_cost_series,
    build_stat_series,
)

BASE = 1767225600  # 2026-01-01 00:00:00 UTC
DETROIT = ZoneInfo("America/Detroit")


def _readings(n=3, step=3600, start=BASE, value=1.5):
    return [
        {"start_time": start + i * step, "duration": step, "value": value}
        for i in range(n)
    ]


# --------------------------------------------------------------------------
# Pure series builder
# --------------------------------------------------------------------------


def test_build_series_basic_cumulative():
    stats = build_stat_series(_readings(3, value=2.0))
    assert len(stats) == 3
    assert [s["sum"] for s in stats] == [2.0, 4.0, 6.0]


def test_build_series_utc_timestamps():
    stats = build_stat_series(_readings(2))
    assert stats[0]["start"] == datetime.fromtimestamp(BASE, tz=UTC)
    assert stats[0]["start"].tzinfo is UTC
    gap = (stats[1]["start"] - stats[0]["start"]).total_seconds()
    assert gap == 3600


def test_build_series_skips_readings_without_start_or_value():
    readings = [
        {"start_time": None, "duration": 3600, "value": 1.0},
        {"start_time": BASE, "duration": 3600, "value": None},
        {"start_time": BASE + 3600, "duration": 3600, "value": 1.0},
    ]
    stats = build_stat_series(readings)
    assert len(stats) == 1
    assert stats[0]["sum"] == 1.0


def test_build_series_cursor_skips_imported():
    readings = _readings(4)
    stats = build_stat_series(readings, after=BASE + 3600, initial_sum=100.0)
    assert len(stats) == 2
    # sum continues from the last previously imported row
    assert [s["sum"] for s in stats] == [101.5, 103.0]


def test_build_series_unsorted_input_is_ordered():
    readings = _readings(3)
    stats = build_stat_series(list(reversed(readings)))
    assert [s["sum"] for s in stats] == [1.5, 3.0, 4.5]
    assert stats[0]["start"] < stats[-1]["start"]


def test_build_series_dst_transition_hourly_gaps_preserved():
    # 2026-03-08 US DST transition: 07:00 UTC = 02:00 EST -> 03:00 EDT.
    # Import uses UTC epoch timestamps throughout, so hourly spacing and
    # local wall-clock rendering stay correct on both sides of the shift.
    dst_utc = datetime(2026, 3, 8, 6, 0, tzinfo=UTC).timestamp()
    stats = build_stat_series(_readings(4, start=dst_utc, value=1.0))
    assert len(stats) == 4
    starts = [s["start"] for s in stats]
    assert (starts[2] - starts[1]).total_seconds() == 3600
    assert (starts[3] - starts[2]).total_seconds() == 3600
    assert starts[1].hour == 7 and starts[2].hour == 8


# --------------------------------------------------------------------------
# Feed integration: parser exposes per-reading series in display units
# --------------------------------------------------------------------------


def test_parser_exposes_readings_series(combined_usage_xml):
    data = parse_green_button([combined_usage_xml])
    assert set(data) == {SERVICE_TYPE_ELECTRIC, SERVICE_TYPE_GAS}
    for service, info in data.items():
        readings = info["readings"]
        assert readings, service
        starts = [r["start_time"] for r in readings]
        assert starts == sorted(starts)
        assert abs(sum(r["value"] for r in readings) - info["total_usage"]) < 1e-6


def test_gas_readings_are_cubic_feet(combined_usage_xml):
    data = parse_green_button([combined_usage_xml])
    gas = data[SERVICE_TYPE_GAS]
    assert gas["unit"] == "ft³"
    # Fixture stores gas in CCF; readings must arrive converted to ft³.
    assert all(r["value"] >= 100 for r in gas["readings"])


# --------------------------------------------------------------------------
# Importer wrapper
# --------------------------------------------------------------------------


def _mock_hass(recorder=True):
    components = {"recorder"} if recorder else set()
    return SimpleNamespace(config=SimpleNamespace(components=components))


@pytest.fixture(autouse=True)
def _fixed_timezone():
    """Deterministic HA default timezone for cost pricing."""
    with patch.object(
        stats_import.dt_util, "get_default_time_zone", return_value=UTC
    ):
        yield


def _patch_recorder(last_stats=None, added=None):
    """Patch recorder seams; returns list of patch context managers."""
    instance = MagicMock()
    instance.async_add_executor_job = AsyncMock(return_value=last_stats or {})

    def _record_add(hass, metadata, stats):
        if added is not None:
            added.append((metadata, list(stats)))

    return [
        patch.object(stats_import, "get_instance", return_value=instance),
        patch.object(stats_import, "async_add_external_statistics", _record_add),
    ]


@pytest.mark.asyncio
async def test_import_recorder_missing_skips():
    with patch.object(stats_import, "get_instance") as gi:
        count = await async_import_service_stats(_mock_hass(recorder=False), "electric", _readings())
    assert count == 0
    gi.assert_not_called()


@pytest.mark.asyncio
async def test_import_full_backfill_from_empty_history():
    added = []
    ctxs = _patch_recorder(last_stats={}, added=added)
    with ctxs[0], ctxs[1]:
        count = await async_import_service_stats(
            _mock_hass(), SERVICE_TYPE_ELECTRIC, _readings(3, value=2.0)
        )
    assert count == 3
    metadata, stats = added[0]
    assert metadata == STATS_METADATA[SERVICE_TYPE_ELECTRIC]
    assert metadata["statistic_id"] == "dte_energy:electric_usage"
    assert metadata["source"] == "dte_energy"
    assert [s["sum"] for s in stats] == [2.0, 4.0, 6.0]


@pytest.mark.asyncio
async def test_import_resumes_from_last_row():
    # Real recorder shape: StatisticsRow['start'] is an epoch float.
    last = {
        "dte_energy:gas_usage": [
            {"start": float(BASE + 3600), "sum": 50.0}
        ]
    }
    added = []
    ctxs = _patch_recorder(last_stats=last, added=added)
    with ctxs[0], ctxs[1]:
        count = await async_import_service_stats(
            _mock_hass(), SERVICE_TYPE_GAS, _readings(3, step=3600, value=5.0)
        )
    assert count == 1  # readings at/before the cursor (BASE, BASE+3600) skipped
    _metadata, stats = added[0]
    assert [s["sum"] for s in stats] == [55.0]


@pytest.mark.asyncio
async def test_import_nothing_new_sends_nothing():
    last = {
        "dte_energy:electric_usage": [
            {"start": datetime.fromtimestamp(BASE + 7200, tz=UTC), "sum": 99.0}
        ],
        "dte_energy:electric_cost": [
            {"start": datetime.fromtimestamp(BASE + 7200, tz=UTC), "sum": 12.0}
        ],
    }
    added = []
    ctxs = _patch_recorder(last_stats=last, added=added)
    with ctxs[0], ctxs[1]:
        count = await async_import_service_stats(
            _mock_hass(), SERVICE_TYPE_ELECTRIC, _readings(3)
        )
    assert count == 0
    assert added == []


@pytest.mark.asyncio
async def test_import_all_stats_imports_each_service_and_swallows_errors():
    data = {
        SERVICE_TYPE_ELECTRIC: {"readings": _readings(2)},
        SERVICE_TYPE_GAS: {"readings": _readings(1)},
        "water": {"readings": None},
    }
    calls = []

    async def fake_import(hass, service_type, readings):
        if service_type == SERVICE_TYPE_GAS:
            raise RuntimeError("boom")
        calls.append(service_type)
        return len(readings)

    with patch.object(stats_import, "async_import_service_stats", fake_import):
        imported = await async_import_all_stats(_mock_hass(), data)

    assert calls == [SERVICE_TYPE_ELECTRIC]
    assert imported == {SERVICE_TYPE_ELECTRIC: 2}


@pytest.mark.asyncio
async def test_metadata_units():
    electric = STATS_METADATA[SERVICE_TYPE_ELECTRIC]
    assert electric["unit_of_measurement"] == "kWh"
    assert electric["has_sum"] is True
    assert electric["mean_type"] == stats_import.StatisticMeanType.NONE

    gas = STATS_METADATA[SERVICE_TYPE_GAS]
    assert gas["unit_of_measurement"] == "ft³"
    assert gas["statistic_id"] == "dte_energy:gas_usage"


# --------------------------------------------------------------------------
# Cost series (D1.2 TOU pricing)
# --------------------------------------------------------------------------


def test_price_table_bands():
    # Thu Jan 1 2026 19:00 UTC = 14:00 EST -> winter weekday peak.
    peak = datetime.fromtimestamp(BASE + 19 * 3600, tz=DETROIT)
    assert electric_price_per_kwh(peak) == 0.24374
    # 09:00 EST same day -> winter off-peak.
    off = datetime.fromtimestamp(BASE + 14 * 3600, tz=DETROIT)
    assert electric_price_per_kwh(off) == 0.15934
    # Sat Jul 4 2026 17:00 EDT -> weekend: summer off-peak.
    sat = datetime(2026, 7, 4, 17, 0, tzinfo=DETROIT)
    assert electric_price_per_kwh(sat) == 0.16144
    # Wed Jul 1 2026 12:00 EDT -> summer weekday peak.
    wed = datetime(2026, 7, 1, 12, 0, tzinfo=DETROIT)
    assert electric_price_per_kwh(wed) == 0.26894


def test_peak_window_edges():
    # Wed Dec 2 2026 (weekday): 10:59 off, 11:00 peak, 18:59 peak, 19:00 off.
    for hour, want_peak in [(10, False), (11, True), (18, True), (19, False)]:
        when = datetime(2026, 12, 2, hour, 59, tzinfo=DETROIT)
        expected = 0.24374 if want_peak else 0.15934
        assert electric_price_per_kwh(when) == expected, hour


def test_gas_cost_flat_rate_per_ccf():
    # 1 CCF = 100 ft3 at 0.95012 -> $0.95012; 1000 ft3 -> $9.5012.
    assert gas_cost(100) == pytest.approx(0.95012)
    assert gas_cost(1000) == pytest.approx(9.5012)


def test_build_cost_series_electric_tou_banding():
    # Hourly readings starting 23:00 UTC Jan 1 = 18:00 EST: one peak hour
    # (0.24374), then 19:00/20:00/21:00 EST off-peak (0.15934 each).
    start = BASE + 23 * 3600
    readings = _readings(4, start=start, value=1.0)
    stats = build_cost_series(
        readings, service_type=SERVICE_TYPE_ELECTRIC, tz=DETROIT
    )
    assert stats[0]["sum"] == pytest.approx(0.24374)
    assert stats[1]["sum"] == pytest.approx(0.24374 + 0.15934)
    assert stats[2]["sum"] == pytest.approx(0.24374 + 2 * 0.15934)
    assert stats[3]["sum"] == pytest.approx(0.24374 + 3 * 0.15934)


def test_build_cost_series_cursor_and_initial_sum():
    readings = _readings(3, value=100.0)
    stats = build_cost_series(
        readings,
        service_type=SERVICE_TYPE_GAS,
        tz=DETROIT,
        after=BASE + 3600,
        initial_sum=7.0,
    )
    assert len(stats) == 1
    assert stats[0]["sum"] == pytest.approx(7.0 + 100 * 0.0095012)


def test_cost_metadata_usd():
    for service in (SERVICE_TYPE_ELECTRIC, SERVICE_TYPE_GAS):
        meta = COST_METADATA[service]
        assert meta["unit_of_measurement"] == "USD"
        assert meta["unit_class"] is None
        assert meta["source"] == "dte_energy"
        assert meta["statistic_id"] == f"dte_energy:{service}_cost"


@pytest.mark.asyncio
async def test_import_sends_usage_and_cost_rows():
    added = []
    ctxs = _patch_recorder(last_stats={}, added=added)
    with ctxs[0], ctxs[1]:
        count = await async_import_service_stats(
            _mock_hass(), SERVICE_TYPE_ELECTRIC, _readings(3, value=1.0)
        )
    assert count == 3
    assert len(added) == 2
    usage_meta, _usage_stats = added[0]
    cost_meta, cost_stats = added[1]
    assert usage_meta["statistic_id"] == "dte_energy:electric_usage"
    assert cost_meta["statistic_id"] == "dte_energy:electric_cost"
    # BASE 00:00-02:00 UTC = 19:00-21:00 EST: all off-peak winter.
    assert cost_stats[-1]["sum"] == pytest.approx(3 * 0.15934)
