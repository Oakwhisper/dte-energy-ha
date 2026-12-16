"""Standalone tests for Green Button XML parsing (no HA dependency).

Loads custom_components/dte_energy/green_button.py directly by file path so
these tests run without Home Assistant installed.
"""

import importlib.util
import io
import zipfile
from pathlib import Path

MODULE_PATH = (
    Path(__file__).parents[1] / "custom_components" / "dte_energy" / "green_button.py"
)
_spec = importlib.util.spec_from_file_location("green_button", MODULE_PATH)
green_button = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(green_button)

FIXTURES = Path(__file__).parent / "fixtures"
SERVICE_TYPE_ELECTRIC = "electric"
SERVICE_TYPE_GAS = "gas"


class TestElectricXMLParsing:
    """Test electric usage XML parsing."""

    def test_parse_electric_data(self):
        """Test parsing electric usage XML."""
        result = green_button.parse_green_button(
            [(FIXTURES / "electric_usage.xml").read_text()]
        )

        assert list(result) == [SERVICE_TYPE_ELECTRIC]
        electric = result[SERVICE_TYPE_ELECTRIC]
        assert electric["service_type"] == SERVICE_TYPE_ELECTRIC
        assert electric["reading_count"] == 3
        # Values: 1500, 1200, 800 with powerOfTenMultiplier=-3
        # Total = (1500 + 1200 + 800) * 0.001 = 3.5 kWh
        assert electric["total_usage"] == 3.5

    def test_readings_sorted_by_time(self):
        """Test that readings are sorted by start time."""
        result = green_button.parse_green_button(
            [(FIXTURES / "electric_usage.xml").read_text()]
        )

        latest = result[SERVICE_TYPE_ELECTRIC]["latest_reading"]
        assert latest["start_time"] == 1704074400


class TestGasXMLParsing:
    """Test gas usage XML parsing."""

    def test_parse_gas_data(self):
        """Test parsing gas usage XML."""
        result = green_button.parse_green_button(
            [(FIXTURES / "gas_usage.xml").read_text()]
        )

        assert list(result) == [SERVICE_TYPE_GAS]
        gas = result[SERVICE_TYPE_GAS]
        assert gas["service_type"] == SERVICE_TYPE_GAS
        assert gas["reading_count"] == 3
        # Values: 3, 4, 5 CCF converted to cubic feet
        # Total = (3 + 4 + 5) * 100 = 1200 ft³
        assert gas["total_usage"] == 1200


class TestCombinedXMLParsing:
    """Test combined (electric + gas) links, as DTE now provides."""

    def test_parse_combined_data(self):
        """One link with both services yields both service summaries."""
        result = green_button.parse_green_button(
            [(FIXTURES / "combined_usage.xml").read_text()]
        )

        assert set(result) == {SERVICE_TYPE_ELECTRIC, SERVICE_TYPE_GAS}
        electric = result[SERVICE_TYPE_ELECTRIC]
        gas = result[SERVICE_TYPE_GAS]

        # Electric: 1500 + 1200 (multiplier -3) + 800 = 3.5 kWh across blocks
        assert electric["reading_count"] == 3
        assert electric["total_usage"] == 3.5
        assert electric["unit"] == "kWh"

        # Gas: (3 + 4 + 5) CCF = 1200 ft³ — NOT mixed into electric totals
        assert gas["reading_count"] == 3
        assert gas["total_usage"] == 1200
        assert gas["unit"] == "ft³"

    def test_blocks_after_other_service_attributed_via_link(self):
        """An electric IntervalBlockList appearing AFTER the gas section is
        still attributed to electric via its UsagePoint link."""
        result = green_button.parse_green_button(
            [(FIXTURES / "combined_usage.xml").read_text()]
        )

        electric = result[SERVICE_TYPE_ELECTRIC]
        assert electric["latest_reading"]["start_time"] == 1704074400
        assert electric["latest_reading"]["value"] == 0.8

    def test_combined_feed_in_zip(self):
        """Green Button zips containing the combined XML parse identically."""
        combined = (FIXTURES / "combined_usage.xml").read_text()
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as archive:
            archive.writestr("combined_usage.xml", combined)

        feeds = green_button.extract_feeds(buf.getvalue(), "application/zip")
        result = green_button.parse_green_button(feeds)

        assert set(result) == {SERVICE_TYPE_ELECTRIC, SERVICE_TYPE_GAS}
        assert result[SERVICE_TYPE_ELECTRIC]["total_usage"] == 3.5
        assert result[SERVICE_TYPE_GAS]["total_usage"] == 1200


class TestEdgeCases:
    """Test edge cases in XML parsing."""

    def test_empty_interval_block(self):
        """Test handling of XML with no readings."""
        xml_data = """<?xml version="1.0" encoding="UTF-8"?>
        <feed xmlns="http://www.w3.org/2005/Atom" xmlns:espi="http://naesb.org/espi">
            <entry>
                <content>
                    <espi:UsagePoint>
                        <espi:ServiceCategory><espi:kind>0</espi:kind></espi:ServiceCategory>
                    </espi:UsagePoint>
                </content>
            </entry>
            <entry>
                <content>
                    <espi:IntervalBlock>
                    </espi:IntervalBlock>
                </content>
            </entry>
        </feed>"""

        result = green_button.parse_green_button([xml_data])

        electric = result[SERVICE_TYPE_ELECTRIC]
        assert electric["reading_count"] == 0
        assert electric["total_usage"] == 0
        assert electric["latest_reading"] is None

    def test_blocks_without_service_context(self):
        """Blocks with no UsagePoint/ReadingType still land in a service
        bucket when only one ReadingType defines the feed."""
        xml_data = """<?xml version="1.0" encoding="UTF-8"?>
        <feed xmlns="http://www.w3.org/2005/Atom" xmlns:espi="http://naesb.org/espi">
            <entry>
                <content>
                    <espi:ReadingType>
                        <espi:commodity>7</espi:commodity>
                        <espi:uom>169</espi:uom>
                        <espi:powerOfTenMultiplier>0</espi:powerOfTenMultiplier>
                    </espi:ReadingType>
                </content>
            </entry>
            <entry>
                <content>
                    <espi:IntervalBlock>
                        <espi:IntervalReading>
                            <espi:timePeriod><espi:start>1</espi:start></espi:timePeriod>
                            <espi:value>2</espi:value>
                        </espi:IntervalReading>
                    </espi:IntervalBlock>
                </content>
            </entry>
        </feed>"""

        result = green_button.parse_green_button([xml_data])

        assert set(result) == {SERVICE_TYPE_GAS}
        assert result[SERVICE_TYPE_GAS]["total_usage"] == 200


if __name__ == "__main__":
    import pytest

    pytest.main([__file__, "-v"])
