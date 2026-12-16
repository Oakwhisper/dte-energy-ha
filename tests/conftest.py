"""Fixtures for DTE Energy tests."""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.dte_energy.const import DOMAIN

# The `hass` fixture comes from pytest-homeassistant-custom-component.


@pytest.fixture
def mock_setup_entry() -> Generator[AsyncMock, None, None]:
    """Override async_setup_entry."""
    with patch(
        f"custom_components.{DOMAIN}.async_setup_entry",
        return_value=True,
    ) as mock_setup:
        yield mock_setup


@pytest.fixture
def fixtures_path() -> Path:
    """Return path to fixtures directory."""
    return Path(__file__).parent / "fixtures"


@pytest.fixture
def electric_usage_xml(fixtures_path: Path) -> str:
    """Load sample electric usage XML."""
    return (fixtures_path / "electric_usage.xml").read_text()


@pytest.fixture
def gas_usage_xml(fixtures_path: Path) -> str:
    """Load sample gas usage XML."""
    return (fixtures_path / "gas_usage.xml").read_text()


@pytest.fixture
def combined_usage_xml(fixtures_path: Path) -> str:
    """Load sample combined (electric + gas) usage XML."""
    return (fixtures_path / "combined_usage.xml").read_text()


@pytest.fixture
def mock_aiohttp_get():
    """Mock aiohttp ClientSession.get."""
    with patch("aiohttp.ClientSession.get") as mock_get:
        yield mock_get


class _FakeAsyncCM:
    """Minimal async context manager yielding a fixed value."""

    def __init__(self, value):
        self._value = value

    async def __aenter__(self):
        return self._value

    async def __aexit__(self, exc_type, exc, tb):
        return False


@pytest.fixture
def patch_client_session():
    """Patcher factory: aiohttp.ClientSession() yields the given response.

    Usage: ``with patch_client_session(mock_response):``
    The session's .get() returns an async CM resolving to mock_response.
    """

    def _patch(mock_response):
        session = MagicMock()
        session.get.return_value = _FakeAsyncCM(mock_response)
        return patch("aiohttp.ClientSession", return_value=_FakeAsyncCM(session))

    return _patch
