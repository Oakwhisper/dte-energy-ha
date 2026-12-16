"""Tests for DTE Energy sensors."""

from __future__ import annotations

from unittest.mock import MagicMock, patch, AsyncMock
import pytest

from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass
from homeassistant.const import UnitOfEnergy, UnitOfVolume

from custom_components.dte_energy.sensor import (
    DTEElectricMeterSensor,
    DTEGasMeterSensor,
    async_setup_entry,
)
from custom_components.dte_energy.coordinator import DTEEnergyCoordinator
from custom_components.dte_energy.const import (
    DOMAIN,
    SERVICE_TYPE_ELECTRIC,
    SERVICE_TYPE_GAS,
)

ELECTRIC_DATA = {
    "service_type": SERVICE_TYPE_ELECTRIC,
    "total_usage": 123.456,
    "unit": "kWh",
    "reading_count": 100,
    "latest_reading": {"value": 1.5, "start_time": 1704074400},
}

GAS_DATA = {
    "service_type": SERVICE_TYPE_GAS,
    "total_usage": 500.0,
    "unit": "ft³",
    "reading_count": 30,
    "latest_reading": {"value": 5.0, "start_time": 1704153600},
}


def make_coordinator(data):
    """Build a mock coordinator with service-keyed data."""
    mock_coordinator = MagicMock(spec=DTEEnergyCoordinator)
    mock_coordinator.data = data
    mock_coordinator.service_types = [svc for svc in (data or {}) if svc]
    mock_coordinator.async_add_listener = MagicMock(return_value=lambda: None)
    return mock_coordinator


def make_entry(entry_id: str = "test-entry-id", title: str = "DTE Electric"):
    """Build a mock config entry."""
    mock_entry = MagicMock()
    mock_entry.entry_id = entry_id
    mock_entry.title = title
    return mock_entry


class TestElectricSensor:
    """Test electric meter sensor."""

    def test_sensor_attributes(self):
        """Test electric sensor has correct attributes."""
        sensor = DTEElectricMeterSensor(make_coordinator({SERVICE_TYPE_ELECTRIC: ELECTRIC_DATA}), make_entry())

        assert sensor.device_class == SensorDeviceClass.ENERGY
        assert sensor.state_class == SensorStateClass.TOTAL_INCREASING
        assert sensor.native_unit_of_measurement == UnitOfEnergy.KILO_WATT_HOUR
        assert sensor.icon == "mdi:flash"
        assert sensor.unique_id == "test-entry-id_electric_meter"
        assert sensor.name == "Electric Meter"

    def test_sensor_state(self):
        """Test electric sensor state value."""
        sensor = DTEElectricMeterSensor(make_coordinator({SERVICE_TYPE_ELECTRIC: ELECTRIC_DATA}), make_entry())

        assert sensor.native_value == 123.456

    def test_sensor_extra_attributes(self):
        """Test electric sensor extra state attributes."""
        sensor = DTEElectricMeterSensor(make_coordinator({SERVICE_TYPE_ELECTRIC: ELECTRIC_DATA}), make_entry())
        attrs = sensor.extra_state_attributes

        assert attrs["reading_count"] == 100
        assert attrs["latest_reading_value"] == 1.5
        assert attrs["latest_reading_time"] == 1704074400

    def test_sensor_no_data(self):
        """Test electric sensor with no data."""
        sensor = DTEElectricMeterSensor(make_coordinator(None), make_entry())

        assert sensor.native_value is None
        assert sensor.extra_state_attributes == {}

    def test_sensor_data_for_other_service_only(self):
        """Electric sensor reads nothing when data has only gas."""
        sensor = DTEElectricMeterSensor(make_coordinator({SERVICE_TYPE_GAS: GAS_DATA}), make_entry())

        assert sensor.native_value is None


class TestGasSensor:
    """Test gas meter sensor."""

    def test_sensor_attributes(self):
        """Test gas sensor has correct attributes."""
        sensor = DTEGasMeterSensor(make_coordinator({SERVICE_TYPE_GAS: GAS_DATA}), make_entry(title="DTE Gas"))

        assert sensor.device_class == SensorDeviceClass.GAS
        assert sensor.state_class == SensorStateClass.TOTAL_INCREASING
        assert sensor.native_unit_of_measurement == UnitOfVolume.CUBIC_FEET
        assert sensor.icon == "mdi:fire"
        assert sensor.unique_id == "test-entry-id_gas_meter"
        assert sensor.name == "Gas Meter"

    def test_sensor_state(self):
        """Test gas sensor state value."""
        sensor = DTEGasMeterSensor(make_coordinator({SERVICE_TYPE_GAS: GAS_DATA}), make_entry(title="DTE Gas"))

        assert sensor.native_value == 500.0


class TestCombinedLink:
    """Test a single link that provides both electric and gas data."""

    def test_each_sensor_reads_own_service(self):
        """Both sensors read from the same combined payload independently."""
        coordinator = make_coordinator(
            {SERVICE_TYPE_ELECTRIC: ELECTRIC_DATA, SERVICE_TYPE_GAS: GAS_DATA}
        )
        entry = make_entry(title="DTE Electric & Gas")

        electric = DTEElectricMeterSensor(coordinator, entry)
        gas = DTEGasMeterSensor(coordinator, entry)

        assert electric.native_value == 123.456
        assert gas.native_value == 500.0

    def test_combined_link_gets_separate_devices(self):
        """A combined link creates one device per service to keep meters distinct."""
        coordinator = make_coordinator(
            {SERVICE_TYPE_ELECTRIC: ELECTRIC_DATA, SERVICE_TYPE_GAS: GAS_DATA}
        )
        entry = make_entry(title="DTE Electric & Gas")

        electric = DTEElectricMeterSensor(coordinator, entry)
        gas = DTEGasMeterSensor(coordinator, entry)

        assert (DOMAIN, "test-entry-id_electric") in electric.device_info["identifiers"]
        assert (DOMAIN, "test-entry-id_gas") in gas.device_info["identifiers"]
        assert electric.device_info["identifiers"] != gas.device_info["identifiers"]

    def test_single_service_link_keeps_entry_device(self):
        """Single-service links keep the original device identity."""
        coordinator = make_coordinator({SERVICE_TYPE_ELECTRIC: ELECTRIC_DATA})
        entry = make_entry(title="DTE Electric")

        electric = DTEElectricMeterSensor(coordinator, entry)

        assert (DOMAIN, "test-entry-id") in electric.device_info["identifiers"]

    @pytest.mark.asyncio
    async def test_setup_entry_creates_both_sensors(self):
        """async_setup_entry creates electric + gas sensors for a combined entry."""
        coordinator = make_coordinator(
            {SERVICE_TYPE_ELECTRIC: ELECTRIC_DATA, SERVICE_TYPE_GAS: GAS_DATA}
        )
        entry = make_entry(title="DTE Electric & Gas")
        hass = MagicMock()
        hass.data = {DOMAIN: {entry.entry_id: coordinator}}

        added: list = []
        await async_setup_entry(hass, entry, added.extend)

        unique_ids = sorted(s.unique_id for s in added)
        assert unique_ids == ["test-entry-id_electric_meter", "test-entry-id_gas_meter"]
        assert any(isinstance(s, DTEElectricMeterSensor) for s in added)
        assert any(isinstance(s, DTEGasMeterSensor) for s in added)

    @pytest.mark.asyncio
    async def test_setup_entry_adds_service_appearing_later(self):
        """If the link starts returning gas data later, a gas sensor is added."""
        coordinator = make_coordinator({SERVICE_TYPE_ELECTRIC: ELECTRIC_DATA})
        entry = make_entry(title="DTE Electric")
        hass = MagicMock()
        hass.data = {DOMAIN: {entry.entry_id: coordinator}}

        added: list = []
        await async_setup_entry(hass, entry, added.extend)
        assert [s.unique_id for s in added] == ["test-entry-id_electric_meter"]

        # Capture the coordinator listener and simulate gas appearing
        listener = coordinator.async_add_listener.call_args[0][0]
        coordinator.data = {SERVICE_TYPE_ELECTRIC: ELECTRIC_DATA, SERVICE_TYPE_GAS: GAS_DATA}
        coordinator.service_types = [SERVICE_TYPE_ELECTRIC, SERVICE_TYPE_GAS]
        await listener()

        assert [s.unique_id for s in added] == [
            "test-entry-id_electric_meter",
            "test-entry-id_gas_meter",
        ]


class TestEnergyDashboardCompatibility:
    """Test Energy Dashboard compatibility requirements."""

    def test_electric_sensor_dashboard_compatible(self):
        """Test electric sensor meets Energy Dashboard requirements."""
        sensor = DTEElectricMeterSensor(make_coordinator({SERVICE_TYPE_ELECTRIC: {"total_usage": 100.0}}), make_entry())

        # Energy Dashboard requires these specific attributes
        assert sensor.device_class == SensorDeviceClass.ENERGY
        assert sensor.state_class == SensorStateClass.TOTAL_INCREASING
        assert sensor.native_unit_of_measurement == UnitOfEnergy.KILO_WATT_HOUR

    def test_gas_sensor_dashboard_compatible(self):
        """Test gas sensor meets Energy Dashboard requirements."""
        sensor = DTEGasMeterSensor(make_coordinator({SERVICE_TYPE_GAS: {"total_usage": 100.0}}), make_entry(title="DTE Gas"))

        # Energy Dashboard requires these specific attributes for gas
        assert sensor.device_class == SensorDeviceClass.GAS
        assert sensor.state_class == SensorStateClass.TOTAL_INCREASING
        assert sensor.native_unit_of_measurement == UnitOfVolume.CUBIC_FEET
