"""Tests for DTE Energy config flow."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch
import pytest

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.dte_energy.const import (
    DOMAIN,
    CONF_USAGE_LINK,
    CONF_SERVICE_TYPE,
    CONF_SERVICE_TYPES,
    SERVICE_TYPE_ELECTRIC,
    SERVICE_TYPE_GAS,
)
from custom_components.dte_energy.config_flow import (
    DTEEnergyConfigFlow,
    _validate_link_format,
)


def make_mock_response(body: str, status: int = 200, content_type: str = "application/xml"):
    """Build an aiohttp-style mock response (coordinator reads bytes)."""
    mock_response = AsyncMock()
    mock_response.status = status
    mock_response.headers = {"Content-Type": content_type}
    mock_response.read = AsyncMock(return_value=body.encode("utf-8"))
    return mock_response


class TestLinkFormatValidation:
    """Test usage link format validation."""

    def test_valid_link_format(self):
        """Test valid DTE usage link format."""
        valid_link = "https://usagedata.dteenergy.com/link/12345678-1234-1234-1234-123456789abc"
        assert _validate_link_format(valid_link) is True

    def test_valid_link_with_whitespace(self):
        """Test valid link with surrounding whitespace."""
        valid_link = "  https://usagedata.dteenergy.com/link/12345678-1234-1234-1234-123456789abc  "
        assert _validate_link_format(valid_link) is True

    def test_valid_link_with_query_string(self):
        """Test link with a query string is accepted."""
        valid_link = "https://usagedata.dteenergy.com/link/12345678-1234-1234-1234-123456789abc?token=***"
        assert _validate_link_format(valid_link) is True

    def test_invalid_link_wrong_domain(self):
        """Test invalid link with wrong domain."""
        invalid_link = "https://example.com/link/12345678-1234-1234-1234-123456789abc"
        assert _validate_link_format(invalid_link) is False

    def test_invalid_link_wrong_path(self):
        """Test invalid link with wrong path."""
        invalid_link = "https://usagedata.dteenergy.com/other/12345678-1234-1234-1234-123456789abc"
        assert _validate_link_format(invalid_link) is False

    def test_invalid_link_http(self):
        """Test that HTTP links are rejected (must be HTTPS)."""
        invalid_link = "http://usagedata.dteenergy.com/link/12345678-1234-1234-1234-123456789abc"
        assert _validate_link_format(invalid_link) is False

    def test_invalid_link_no_uuid(self):
        """Test invalid link without UUID."""
        invalid_link = "https://usagedata.dteenergy.com/link/"
        assert _validate_link_format(invalid_link) is False


class TestConfigFlow:
    """Test config flow."""

    @pytest.mark.asyncio
    async def test_form_shows_on_init(self, hass: HomeAssistant):
        """Test that the form is shown on initialization."""
        flow = DTEEnergyConfigFlow()
        flow.hass = hass

        result = await flow.async_step_user()

        assert result["type"] == FlowResultType.FORM
        assert result["step_id"] == "user"
        assert result["errors"] == {}

    @pytest.mark.asyncio
    async def test_successful_electric_setup(self, hass: HomeAssistant, electric_usage_xml: str, patch_client_session):
        """Test successful setup with electric link."""
        mock_response = make_mock_response(electric_usage_xml)

        with patch_client_session(mock_response):

            flow = DTEEnergyConfigFlow()
            flow.hass = hass
            flow._async_abort_entries_match = lambda x: None

            result = await flow.async_step_user({
                CONF_USAGE_LINK: "https://usagedata.dteenergy.com/link/12345678-1234-1234-1234-123456789abc"
            })

            assert result["type"] == FlowResultType.CREATE_ENTRY
            assert result["title"] == "DTE Electric"
            assert result["data"][CONF_SERVICE_TYPES] == [SERVICE_TYPE_ELECTRIC]
            # Back-compat key still written for single-service entries
            assert result["data"][CONF_SERVICE_TYPE] == SERVICE_TYPE_ELECTRIC

    @pytest.mark.asyncio
    async def test_successful_gas_setup(self, hass: HomeAssistant, gas_usage_xml: str, patch_client_session):
        """Test successful setup with gas link."""
        mock_response = make_mock_response(gas_usage_xml)

        with patch_client_session(mock_response):

            flow = DTEEnergyConfigFlow()
            flow.hass = hass
            flow._async_abort_entries_match = lambda x: None

            result = await flow.async_step_user({
                CONF_USAGE_LINK: "https://usagedata.dteenergy.com/link/87654321-4321-4321-4321-cba987654321"
            })

            assert result["type"] == FlowResultType.CREATE_ENTRY
            assert result["title"] == "DTE Gas"
            assert result["data"][CONF_SERVICE_TYPES] == [SERVICE_TYPE_GAS]
            assert result["data"][CONF_SERVICE_TYPE] == SERVICE_TYPE_GAS

    @pytest.mark.asyncio
    async def test_successful_combined_setup(self, hass: HomeAssistant, combined_usage_xml: str, patch_client_session):
        """Test that a combined DTE link creates one entry covering both services."""
        mock_response = make_mock_response(combined_usage_xml)

        with patch_client_session(mock_response):

            flow = DTEEnergyConfigFlow()
            flow.hass = hass
            flow._async_abort_entries_match = lambda x: None

            result = await flow.async_step_user({
                CONF_USAGE_LINK: "https://usagedata.dteenergy.com/link/12345678-1234-1234-1234-123456789abc"
            })

            assert result["type"] == FlowResultType.CREATE_ENTRY
            assert result["title"] == "DTE Electric & Gas"
            assert result["data"][CONF_SERVICE_TYPES] == [SERVICE_TYPE_ELECTRIC, SERVICE_TYPE_GAS]
            # No single-service back-compat key when both services are present
            assert CONF_SERVICE_TYPE not in result["data"]

    @pytest.mark.asyncio
    async def test_invalid_link_format_error(self, hass: HomeAssistant):
        """Test error on invalid link format."""
        flow = DTEEnergyConfigFlow()
        flow.hass = hass

        result = await flow.async_step_user({
            CONF_USAGE_LINK: "https://example.com/invalid"
        })

        assert result["type"] == FlowResultType.FORM
        assert result["errors"] == {"base": "invalid_link"}

    @pytest.mark.asyncio
    async def test_connection_error(self, hass: HomeAssistant, patch_client_session):
        """Test error when connection fails."""
        mock_response = AsyncMock()
        mock_response.status = 500

        with patch_client_session(mock_response):

            flow = DTEEnergyConfigFlow()
            flow.hass = hass

            result = await flow.async_step_user({
                CONF_USAGE_LINK: "https://usagedata.dteenergy.com/link/12345678-1234-1234-1234-123456789abc"
            })

            assert result["type"] == FlowResultType.FORM
            assert result["errors"] == {"base": "cannot_connect"}
