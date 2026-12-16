"""Tests for the DTE statistics importer."""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.dte_energy import stats_import
from custom_components.dte_energy.const import (
    SERVICE_TYPE_ELECTRIC,
    SERVICE_TYPE_GAS,
)
from custom_components.dte_energy.green_button import parse_green_button
from custom_components.dte_energy.stats_import import (
    STATS_METADATA,
    async_import_all_stats,
    async_import_service_stats,
    build_stat_series,
)

BASE = 1767225600  # 2026-01-01 00:00:00 UTC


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
    last = {
        "dte_energy:gas_usage": [
            {"start": datetime.fromtimestamp(BASE + 3600, tz=UTC), "sum": 50.0}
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
        ]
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
