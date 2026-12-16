"""Pure Green Button XML parsing for DTE Energy feeds (no HA dependencies).

DTE share links historically served one commodity per link (electric OR
gas). DTE now serves a single link containing BOTH services in the same
Atom feed (or zip of XML files). Parsing therefore groups readings by
commodity instead of collecting them globally.

Grouping strategy (defensive — no public spec for the combined feed):
1. UsagePoint entries map their atom:id / link hrefs to a commodity via
   ServiceCategory kind (0 = electricity, 1 = gas).
2. IntervalBlock entries are attributed via their atom:link hrefs when
   they reference a UsagePoint, otherwise by document order (the
   service context most recently opened by a UsagePoint/ReadingType).
3. ReadingType entries set the multiplier/uom for their service; the
   commodity/uom codes on the ReadingType also identify the service.
"""

from __future__ import annotations

import io
import logging
import xml.etree.ElementTree as ET
import zipfile
from typing import Any

_LOGGER = logging.getLogger(__name__)

NAMESPACES = {
    "atom": "http://www.w3.org/2005/Atom",
    "espi": "http://naesb.org/espi",
}

SERVICE_TYPE_ELECTRIC = "electric"
SERVICE_TYPE_GAS = "gas"

CCF_TO_CUBIC_FEET = 100

# espi ServiceCategory kind -> service type
_KIND_TO_SERVICE = {0: SERVICE_TYPE_ELECTRIC, 1: SERVICE_TYPE_GAS}
# espi ReadingType commodity -> service type (1 = electricity, 7 = natural gas)
_COMMODITY_TO_SERVICE = {1: SERVICE_TYPE_ELECTRIC, 7: SERVICE_TYPE_GAS}
# espi ReadingType uom codes
_UOM_WH = 72
_UOM_KWH = 132
_UOM_ELECTRIC = {_UOM_WH, _UOM_KWH}
_UOM_GAS_THERM_CCF = {119, 169}  # therm, CCF
# No household's *median hourly* consumption exceeds 100 kWh, while raw
# watt-hour readings mediate in the hundreds. Used only when the feed
# carries no ReadingType units for electric.
_WH_MEDIAN_THRESHOLD = 100.0


def _int_or_none(text: str | None) -> int | None:
    if not text:
        return None
    try:
        return int(text)
    except ValueError:
        return None


def service_from_reading_type(reading_type: ET.Element) -> str | None:
    """Detect the commodity of a ReadingType element."""
    commodity = reading_type.find("espi:commodity", NAMESPACES)
    if commodity is not None:
        svc = _COMMODITY_TO_SERVICE.get(_int_or_none(commodity.text) or 0)
        if svc:
            return svc
    uom_elem = reading_type.find("espi:uom", NAMESPACES)
    uom = _int_or_none(uom_elem.text) if uom_elem is not None else None
    if uom in _UOM_ELECTRIC:
        return SERVICE_TYPE_ELECTRIC
    if uom in _UOM_GAS_THERM_CCF:
        return SERVICE_TYPE_GAS
    return None


def _usage_point_tokens(entry: ET.Element) -> set[str]:
    """Resource tokens (trailing path segments) identifying an entry's UsagePoint.

    ESPI feeds reference usage points through atom ids and link hrefs such
    as ``/espi/1/rsc/UsagePoint/abc123``. The trailing segment is the shared
    key between a UsagePoint entry and the IntervalBlock entries that belong
    to it.
    """
    tokens: set[str] = set()
    id_elem = entry.find("atom:id", NAMESPACES)
    candidates = [id_elem.text if id_elem is not None else ""]
    for link in entry.findall("atom:link", NAMESPACES):
        candidates.append(link.get("href", ""))
    for value in candidates:
        if not value:
            continue
        lowered = value.lower()
        if "usagepoint" in lowered or "usage-point" in lowered:
            tail = lowered.rstrip("/").rsplit("/", 1)[-1]
            if tail:
                tokens.add(tail)
    return tokens


class _ServiceState:
    """Accumulates readings for one commodity while walking a feed."""

    def __init__(self, service_type: str) -> None:
        self.service_type = service_type
        self.reading_type_seen = False
        self.multiplier = 1.0
        self.uom: int | None = None
        self.readings: list[dict[str, Any]] = []

    def set_reading_type(self, reading_type: ET.Element) -> None:
        if self.reading_type_seen:
            return  # first ReadingType per service wins
        self.reading_type_seen = True
        power = reading_type.find("espi:powerOfTenMultiplier", NAMESPACES)
        power_value = _int_or_none(power.text) if power is not None else None
        if power_value is not None:
            self.multiplier = 10**power_value
        uom_elem = reading_type.find("espi:uom", NAMESPACES)
        if uom_elem is not None:
            self.uom = _int_or_none(uom_elem.text)

    def add_block(self, block: ET.Element) -> None:
        for interval in block.findall("espi:IntervalReading", NAMESPACES):
            value_elem = interval.find("espi:value", NAMESPACES)
            if value_elem is None or not value_elem.text:
                continue
            raw = _int_or_none(value_elem.text)
            if raw is None:
                try:
                    raw_value = float(value_elem.text)
                except ValueError:
                    continue
            else:
                raw_value = float(raw)
            start_time = None
            duration = None
            time_period = interval.find("espi:timePeriod", NAMESPACES)
            if time_period is not None:
                start_elem = time_period.find("espi:start", NAMESPACES)
                duration_elem = time_period.find("espi:duration", NAMESPACES)
                if start_elem is not None:
                    start_time = _int_or_none(start_elem.text)
                if duration_elem is not None:
                    duration = _int_or_none(duration_elem.text)
            self.readings.append(
                {
                    "value": raw_value * self.multiplier,
                    "start_time": start_time,
                    "duration": duration,
                }
            )

    def _electric_scale(self, readings: list[dict[str, Any]]) -> float:
        """Scale factor turning multiplier-scaled readings into kWh.

        ESPI uom 72 means watt-hours and 132 means kilowatt-hours. DTE's
        combined feed serves raw Wh; applying only the multiplier and
        labelling the result kWh inflated usage 1000x. When the feed has
        no ReadingType units, fall back on reading magnitude.
        """
        if self.uom == _UOM_WH:
            return 0.001
        if self.uom == _UOM_KWH:
            return 1.0
        values = sorted(abs(r["value"]) for r in readings if r["value"] is not None)
        if values and values[len(values) // 2] > _WH_MEDIAN_THRESHOLD:
            _LOGGER.warning(
                "DTE electric readings have no ReadingType units; median "
                "%.1f looks like watt-hours - converting to kWh",
                values[len(values) // 2],
            )
            return 0.001
        return 1.0

    def finalize(self) -> dict[str, Any]:
        readings = sorted(self.readings, key=lambda r: r["start_time"] or 0)
        if self.service_type == SERVICE_TYPE_ELECTRIC:
            unit = "kWh"
            scale = self._electric_scale(readings)
            if scale != 1.0:
                for reading in readings:
                    reading["value"] *= scale
        else:
            unit = "ft³"
            if self.uom in _UOM_GAS_THERM_CCF:
                for reading in readings:
                    reading["value"] *= CCF_TO_CUBIC_FEET
        total = sum(r["value"] for r in readings)
        return {
            "total_usage": round(total, 3),
            "unit": unit,
            "reading_count": len(readings),
            "latest_reading": readings[-1] if readings else None,
            "service_type": self.service_type,
            # Full per-interval series (electric: hourly, gas: daily) in
            # display units; consumed by the statistics importer.
            "readings": readings,
        }


def extract_feeds(payload: bytes, content_type: str = "") -> list[str]:
    """Return the XML documents contained in an HTTP response body.

    DTE links normally serve a single Atom XML document; Green Button
    exports are sometimes delivered as a zip of XML files.
    """
    looks_like_zip = payload[:4] == b"PK\x03\x04" or "zip" in content_type.lower()
    if looks_like_zip:
        try:
            with zipfile.ZipFile(io.BytesIO(payload)) as archive:
                return [
                    archive.read(name).decode("utf-8", errors="replace")
                    for name in archive.namelist()
                    if name.lower().endswith(".xml")
                ]
        except zipfile.BadZipFile:
            pass
    return [payload.decode("utf-8", errors="replace")]


def collect_states(feed_texts: list[str]) -> dict[str, _ServiceState]:
    """Parse one or more Atom feeds into per-service accumulation states."""
    states: dict[str, _ServiceState] = {}

    def state_for(service_type: str) -> _ServiceState:
        if service_type not in states:
            states[service_type] = _ServiceState(service_type)
        return states[service_type]

    for feed_text in feed_texts:
        root = ET.fromstring(feed_text)
        entries = root.findall("atom:entry", NAMESPACES)
        if not entries:
            entries = [root]

        # Pass 1: map usage-point tokens and service categories.
        point_map: dict[str, str] = {}
        usage_point_seen = False
        for entry in entries:
            usage_point = entry.find(".//espi:UsagePoint", NAMESPACES)
            if usage_point is None:
                continue
            usage_point_seen = True
            kind_elem = usage_point.find(
                "espi:ServiceCategory/espi:kind", NAMESPACES
            )
            kind = _int_or_none(kind_elem.text) if kind_elem is not None else 0
            service_type = _KIND_TO_SERVICE.get(kind or 0, SERVICE_TYPE_ELECTRIC)
            for token in _usage_point_tokens(entry):
                point_map[token] = service_type

        # Pass 2: walk entries in document order; attribute reading types
        # and interval blocks to the current service context.
        current: str | None = None
        deferred_blocks: list[tuple[ET.Element, str | None]] = []
        for entry in entries:
            usage_point = entry.find(".//espi:UsagePoint", NAMESPACES)
            if usage_point is not None:
                kind_elem = usage_point.find(
                    "espi:ServiceCategory/espi:kind", NAMESPACES
                )
                kind = _int_or_none(kind_elem.text) if kind_elem is not None else 0
                current = _KIND_TO_SERVICE.get(kind or 0, SERVICE_TYPE_ELECTRIC)
                continue

            reading_type = entry.find(".//espi:ReadingType", NAMESPACES)
            if reading_type is not None:
                service_type = service_from_reading_type(reading_type) or current
                if service_type:
                    current = service_type
                    state_for(service_type).set_reading_type(reading_type)
                continue

            blocks = entry.findall(".//espi:IntervalBlock", NAMESPACES)
            if not blocks:
                continue
            linked_service: str | None = None
            for token in _usage_point_tokens(entry):
                if token in point_map:
                    linked_service = point_map[token]
                    break
            target = linked_service or current
            if target is None and len(states) == 1:
                target = next(iter(states))
            for block in blocks:
                if target:
                    state_for(target).add_block(block)
                else:
                    deferred_blocks.append((block, linked_service))

        # Pass 3: blocks that arrived before any service context existed.
        for block, _linked in deferred_blocks:
            if len(states) == 1:
                next(iter(states.values())).add_block(block)
            elif current:
                state_for(current).add_block(block)

        if not usage_point_seen and not states:
            continue

    return states


def parse_green_button(feed_texts: list[str]) -> dict[str, dict[str, Any]]:
    """Parse Green Button feed documents into per-service summaries.

    Returns a mapping of service type ("electric"/"gas") to a dict with
    ``total_usage``, ``unit``, ``reading_count``, ``latest_reading`` and
    ``service_type``. Services absent from the feed are omitted.
    """
    return {
        service_type: state.finalize()
        for service_type, state in collect_states(feed_texts).items()
    }
