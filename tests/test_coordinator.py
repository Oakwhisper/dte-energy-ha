"""Tests for DTE Energy coordinator."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch
import pytest

from custom_components.dte_energy.coordinator import (
    DTEEnergyCoordinator,
    validate_usage_link,
)
from custom_components.dte_energy.const import SERVICE_TYPE_ELECTRIC, SERVICE_TYPE_GAS


def make_mock_response(body: str, status: int = 200, content_type: str = "application/xml"):
    """Build an aiohttp-style mock response for the new byte-reading coordinator."""
    mock_response = AsyncMock()
    mock_response.status = status
    mock_response.headers = {"Content-Type": content_type}
    mock_response.read = AsyncMock(return_value=body.encode("utf-8"))
    return mock_response


class TestGreenButtonXMLParsing:
    """Test Green Button XML parsing."""

    async def test_parse_electric_data(self, hass, electric_usage_xml: str):
        """Test parsing electric usage XML."""
        coordinator = DTEEnergyCoordinator(
            hass=hass,
            usage_link="https://usagedata.dteenergy.com/link/test-uuid",
        )

        result = coordinator._parse_green_button_xml(electric_usage_xml)

        assert list(result) == [SERVICE_TYPE_ELECTRIC]
        electric = result[SERVICE_TYPE_ELECTRIC]
        assert electric["service_type"] == SERVICE_TYPE_ELECTRIC
        assert electric["unit"] == "kWh"
        assert electric["reading_count"] == 3
        # Values are 1500, 1200, 800 with powerOfTenMultiplier=-3 (divide by 1000)
        # Total = (1500 + 1200 + 800) * 0.001 = 3.5 kWh
        assert electric["total_usage"] == 3.5

    async def test_parse_gas_data(self, hass, gas_usage_xml: str):
        """Test parsing gas usage XML."""
        coordinator = DTEEnergyCoordinator(
            hass=hass,
            usage_link="https://usagedata.dteenergy.com/link/test-uuid",
        )

        result = coordinator._parse_green_button_xml(gas_usage_xml)

        assert list(result) == [SERVICE_TYPE_GAS]
        gas = result[SERVICE_TYPE_GAS]
        assert gas["service_type"] == SERVICE_TYPE_GAS
        assert gas["unit"] == "ft³"
        assert gas["reading_count"] == 3
        # Values are 3, 4, 5 CCF, converted to cubic feet (x100)
        # Total = (3 + 4 + 5) * 100 = 1200 cubic feet
        assert gas["total_usage"] == 1200

    async def test_parse_combined_data(self, hass, combined_usage_xml: str):
        """Test parsing a combined electric + gas feed (DTE's current format)."""
        coordinator = DTEEnergyCoordinator(
            hass=hass,
            usage_link="https://usagedata.dteenergy.com/link/test-uuid",
        )

        result = coordinator._parse_green_button_xml(combined_usage_xml)

        assert set(result) == {SERVICE_TYPE_ELECTRIC, SERVICE_TYPE_GAS}
        # Services stay separated: no cross-contamination of totals
        assert result[SERVICE_TYPE_ELECTRIC]["total_usage"] == 3.5
        assert result[SERVICE_TYPE_ELECTRIC]["reading_count"] == 3
        assert result[SERVICE_TYPE_GAS]["total_usage"] == 1200
        assert result[SERVICE_TYPE_GAS]["reading_count"] == 3

    async def test_readings_sorted_by_time(self, hass, electric_usage_xml: str):
        """Test that readings are sorted by start time."""
        coordinator = DTEEnergyCoordinator(
            hass=hass,
            usage_link="https://usagedata.dteenergy.com/link/test-uuid",
        )

        result = coordinator._parse_green_button_xml(electric_usage_xml)

        # Latest reading should be the one with highest start time
        assert result[SERVICE_TYPE_ELECTRIC]["latest_reading"]["start_time"] == 1704074400


class TestCoordinatorDataFetching:
    """Test coordinator data fetching."""

    @pytest.mark.asyncio
    async def test_successful_fetch(self, hass, electric_usage_xml: str, patch_client_session):
        """Test successful data fetch."""
        mock_response = make_mock_response(electric_usage_xml)

        with patch_client_session(mock_response):

            coordinator = DTEEnergyCoordinator(
                hass=hass,
                usage_link="https://usagedata.dteenergy.com/link/test-uuid",
            )

            result = await coordinator._async_update_data()

            assert result[SERVICE_TYPE_ELECTRIC]["service_type"] == SERVICE_TYPE_ELECTRIC
            assert result[SERVICE_TYPE_ELECTRIC]["total_usage"] == 3.5

    @pytest.mark.asyncio
    async def test_successful_fetch_combined(self, hass, combined_usage_xml: str, patch_client_session):
        """Test fetching a combined feed yields both services."""
        mock_response = make_mock_response(combined_usage_xml)

        with patch_client_session(mock_response):

            coordinator = DTEEnergyCoordinator(
                hass=hass,
                usage_link="https://usagedata.dteenergy.com/link/test-uuid",
            )

            result = await coordinator._async_update_data()

            assert set(result) == {SERVICE_TYPE_ELECTRIC, SERVICE_TYPE_GAS}

    @pytest.mark.asyncio
    async def test_requested_service_types_filter(self, hass, combined_usage_xml: str, patch_client_session):
        """A legacy single-service entry keeps only its own service."""
        mock_response = make_mock_response(combined_usage_xml)

        with patch_client_session(mock_response):

            coordinator = DTEEnergyCoordinator(
                hass=hass,
                usage_link="https://usagedata.dteenergy.com/link/test-uuid",
                service_types=[SERVICE_TYPE_ELECTRIC],
            )

            result = await coordinator._async_update_data()

            assert list(result) == [SERVICE_TYPE_ELECTRIC]
            assert result[SERVICE_TYPE_ELECTRIC]["total_usage"] == 3.5

    @pytest.mark.asyncio
    async def test_http_error(self, hass, patch_client_session):
        """Test handling of HTTP errors."""
        mock_response = AsyncMock()
        mock_response.status = 404

        with patch_client_session(mock_response):

            coordinator = DTEEnergyCoordinator(
                hass=hass,
                usage_link="https://usagedata.dteenergy.com/link/test-uuid",
            )

            from homeassistant.helpers.update_coordinator import UpdateFailed
            with pytest.raises(UpdateFailed, match="HTTP 404"):
                await coordinator._async_update_data()


class TestValidateUsageLink:
    """Test usage link validation."""

    @pytest.mark.asyncio
    async def test_validate_electric_link(self, hass, electric_usage_xml: str, patch_client_session):
        """Test validating an electric usage link."""
        mock_response = make_mock_response(electric_usage_xml)

        with patch_client_session(mock_response):

            result = await validate_usage_link(
                hass=hass,
                usage_link="https://usagedata.dteenergy.com/link/test-uuid",
            )

            assert result["service_types"] == [SERVICE_TYPE_ELECTRIC]
            # Back-compat summary fields
            assert result["service_type"] == SERVICE_TYPE_ELECTRIC
            assert result["unit"] == "kWh"
            assert result["reading_count"] == 3

    @pytest.mark.asyncio
    async def test_validate_combined_link(self, hass, combined_usage_xml: str, patch_client_session):
        """Test validating a combined (electric + gas) usage link."""
        mock_response = make_mock_response(combined_usage_xml)

        with patch_client_session(mock_response):

            result = await validate_usage_link(
                hass=hass,
                usage_link="https://usagedata.dteenergy.com/link/test-uuid",
            )

            assert result["service_types"] == [SERVICE_TYPE_ELECTRIC, SERVICE_TYPE_GAS]
            assert set(result["services"]) == {SERVICE_TYPE_ELECTRIC, SERVICE_TYPE_GAS}
