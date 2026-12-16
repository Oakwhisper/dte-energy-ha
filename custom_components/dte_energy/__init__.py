"""The DTE Energy integration."""

from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .const import CONF_SERVICE_TYPE, CONF_SERVICE_TYPES, CONF_USAGE_LINK, DOMAIN
from .coordinator import DTEEnergyCoordinator
from .stats_import import async_import_all_stats

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [Platform.SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up DTE Energy from a config entry."""
    hass.data.setdefault(DOMAIN, {})

    usage_link = entry.data[CONF_USAGE_LINK]
    service_types = entry.data.get(CONF_SERVICE_TYPES)
    if not service_types:
        legacy_service_type = entry.data.get(CONF_SERVICE_TYPE)
        if legacy_service_type:
            service_types = [legacy_service_type]

    coordinator = DTEEnergyCoordinator(
        hass, usage_link, service_types=service_types, config_entry=entry
    )

    # Fetch initial data
    await coordinator.async_config_entry_first_refresh()

    hass.data[DOMAIN][entry.entry_id] = coordinator

    # Inject the raw interval series (hourly electric, daily gas) into
    # long-term statistics so the Energy Dashboard keeps native granularity.
    async def _import_stats() -> None:
        await async_import_all_stats(hass, coordinator.data or {})

    def _schedule_stats_import() -> None:
        hass.async_create_task(_import_stats())

    entry.async_on_unload(coordinator.async_add_listener(_schedule_stats_import))
    await _import_stats()

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    if unload_ok := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        hass.data[DOMAIN].pop(entry.entry_id)

    return unload_ok
