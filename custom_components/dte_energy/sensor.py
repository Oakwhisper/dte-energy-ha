"""Sensor platform for DTE Energy integration."""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfEnergy, UnitOfVolume
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import (
    DOMAIN,
    SERVICE_TYPE_ELECTRIC,
    SERVICE_TYPE_GAS,
)
from .coordinator import DTEEnergyCoordinator

_LOGGER = logging.getLogger(__name__)

SERVICE_LABELS = {SERVICE_TYPE_ELECTRIC: "Electric", SERVICE_TYPE_GAS: "Gas"}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up DTE Energy sensors based on a config entry.

    A DTE link may contain electric data, gas data, or both; one sensor is
    created per service present, and newly appearing services (e.g. a link
    that later starts returning gas data) are added on update.
    """
    coordinator: DTEEnergyCoordinator = hass.data[DOMAIN][entry.entry_id]

    sensor_classes = {
        SERVICE_TYPE_ELECTRIC: DTEElectricMeterSensor,
        SERVICE_TYPE_GAS: DTEGasMeterSensor,
    }

    def entities_for(services: list[str]) -> list[SensorEntity]:
        return [
            sensor_classes[service](coordinator, entry)
            for service in services
            if service in sensor_classes
        ]

    added = list(coordinator.service_types)
    async_add_entities(entities_for(added))

    async def _async_add_new_services() -> None:
        new_services = [svc for svc in coordinator.service_types if svc not in added]
        if new_services:
            added.extend(new_services)
            _LOGGER.debug("DTE link now provides new service(s): %s", new_services)
            async_add_entities(entities_for(new_services))

    entry.async_on_unload(coordinator.async_add_listener(_async_add_new_services))


class DTEBaseSensor(CoordinatorEntity[DTEEnergyCoordinator], SensorEntity):
    """Base class for DTE Energy sensors."""

    _attr_has_entity_name = True
    _attr_state_class = SensorStateClass.TOTAL_INCREASING

    def __init__(
        self,
        coordinator: DTEEnergyCoordinator,
        entry: ConfigEntry,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        self._entry = entry

    @property
    def _service_type(self) -> str:
        """Return this sensor's service type."""
        raise NotImplementedError

    @property
    def _service_data(self) -> dict[str, Any]:
        """Return the coordinator data for this sensor's service."""
        return (self.coordinator.data or {}).get(self._service_type, {})

    @property
    def device_info(self) -> DeviceInfo:
        """Return device info; a combined link gets one device per service."""
        services = (self.coordinator.data or {}) if self.coordinator else {}
        if len(services) > 1:
            label = SERVICE_LABELS.get(self._service_type, self._service_type)
            return DeviceInfo(
                identifiers={(DOMAIN, f"{self._entry.entry_id}_{self._service_type}")},
                name=f"DTE {label}",
                manufacturer="DTE Energy",
                entry_type=DeviceEntryType.SERVICE,
            )
        return DeviceInfo(
            identifiers={(DOMAIN, self._entry.entry_id)},
            name=self._entry.title,
            manufacturer="DTE Energy",
            entry_type=DeviceEntryType.SERVICE,
        )

    @property
    def native_value(self) -> float | None:
        """Return the state of the sensor."""
        return self._service_data.get("total_usage")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return extra state attributes."""
        data = self._service_data
        if not data:
            return {}

        attrs = {"reading_count": data.get("reading_count")}

        latest = data.get("latest_reading")
        if latest:
            attrs["latest_reading_value"] = latest.get("value")
            attrs["latest_reading_time"] = latest.get("start_time")

        return attrs


class DTEElectricMeterSensor(DTEBaseSensor):
    """Sensor for DTE Electric meter readings."""

    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_icon = "mdi:flash"

    def __init__(
        self,
        coordinator: DTEEnergyCoordinator,
        entry: ConfigEntry,
    ) -> None:
        """Initialize the electric sensor."""
        super().__init__(coordinator, entry)
        self._attr_unique_id = f"{entry.entry_id}_electric_meter"
        self._attr_name = "Electric Meter"

    @property
    def _service_type(self) -> str:
        return SERVICE_TYPE_ELECTRIC


class DTEGasMeterSensor(DTEBaseSensor):
    """Sensor for DTE Gas meter readings."""

    _attr_device_class = SensorDeviceClass.GAS
    _attr_native_unit_of_measurement = UnitOfVolume.CUBIC_FEET
    _attr_icon = "mdi:fire"

    def __init__(
        self,
        coordinator: DTEEnergyCoordinator,
        entry: ConfigEntry,
    ) -> None:
        """Initialize the gas sensor."""
        super().__init__(coordinator, entry)
        self._attr_unique_id = f"{entry.entry_id}_gas_meter"
        self._attr_name = "Gas Meter"

    @property
    def _service_type(self) -> str:
        return SERVICE_TYPE_GAS
