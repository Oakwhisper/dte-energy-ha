"""Data coordinator for DTE Energy integration."""

from __future__ import annotations

import logging
import xml.etree.ElementTree as ET
from datetime import timedelta
from typing import Any

import aiohttp
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import (
    DEFAULT_UPDATE_INTERVAL,
    DOMAIN,
    SERVICE_TYPE_ELECTRIC,
    SERVICE_TYPE_GAS,
)
from .green_button import extract_feeds, parse_green_button

_LOGGER = logging.getLogger(__name__)

KNOWN_SERVICES = (SERVICE_TYPE_ELECTRIC, SERVICE_TYPE_GAS)


class DTEEnergyCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Coordinator to fetch DTE Energy usage data.

    ``data`` is keyed by service type (``"electric"`` / ``"gas"``); each
    value holds ``total_usage``, ``unit``, ``reading_count`` and
    ``latest_reading``. DTE links may contain one or both services.
    """

    def __init__(
        self,
        hass: HomeAssistant,
        usage_link: str,
        service_type: str | None = None,
        service_types: list[str] | None = None,
        config_entry: ConfigEntry | None = None,
    ) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=config_entry,
            name=DOMAIN,
            update_interval=timedelta(hours=DEFAULT_UPDATE_INTERVAL),
        )
        self.usage_link = usage_link
        if service_types:
            self._requested: list[str] | None = list(service_types)
        elif service_type:
            self._requested = [service_type]
        else:
            self._requested = None

    @property
    def service_types(self) -> list[str]:
        """Return the service types present in the latest data."""
        return [svc for svc in KNOWN_SERVICES if svc in (self.data or {})]

    @property
    def service_type(self) -> str | None:
        """Return the first detected service type (back-compat helper)."""
        types = self.service_types
        return types[0] if types else None

    async def _async_update_data(self) -> dict[str, Any]:
        """Fetch data from DTE Energy."""
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(
                    self.usage_link, timeout=aiohttp.ClientTimeout(total=60)
                ) as response:
                    if response.status != 200:
                        raise UpdateFailed(f"Error fetching data: HTTP {response.status}")
                    content_type = response.headers.get("Content-Type", "")
                    payload = await response.read()
        except aiohttp.ClientError as err:
            raise UpdateFailed(f"Error communicating with DTE Energy: {err}") from err

        try:
            feed_texts = extract_feeds(payload, content_type)
            if not feed_texts:
                raise UpdateFailed("No Green Button XML found in DTE Energy response")
            data = parse_green_button(feed_texts)
        except ET.ParseError as err:
            raise UpdateFailed(f"Error parsing Green Button XML: {err}") from err

        if not data:
            raise UpdateFailed("No interval data found in Green Button XML")

        if self._requested:
            filtered = {svc: info for svc, info in data.items() if svc in self._requested}
            # Never filter the entry down to nothing; prefer real data over
            # a stale recorded service type.
            if filtered:
                data = filtered

        return data

    def _parse_green_button_xml(self, xml_data: str) -> dict[str, dict[str, Any]]:
        """Parse Green Button XML data into per-service summaries."""
        return parse_green_button([xml_data])


async def validate_usage_link(hass: HomeAssistant, usage_link: str) -> dict[str, Any]:
    """Validate a DTE usage link and return service info."""
    coordinator = DTEEnergyCoordinator(hass, usage_link)
    data = await coordinator._async_update_data()
    service_types = [svc for svc in KNOWN_SERVICES if svc in data]
    first = data[service_types[0]] if service_types else {}
    return {
        "service_types": service_types,
        "services": data,
        # Back-compat summary fields (first service)
        "service_type": service_types[0] if service_types else None,
        "total_usage": first.get("total_usage"),
        "unit": first.get("unit"),
        "reading_count": first.get("reading_count"),
    }
