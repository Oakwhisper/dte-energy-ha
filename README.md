# DTE Energy Home Assistant Integration

A custom Home Assistant integration that fetches energy usage data from DTE Energy using their shareable Green Button data links.

## Features

- **Electric Usage Tracking**: Hourly kWh readings with 13 months of history
- **Gas Usage Tracking**: Daily readings in cubic feet with 13 months of history
- **Combined Links Supported**: DTE now issues a single share link that contains both electric and gas usage — one link creates both sensors
- **Hourly Electric / Daily Gas in the Energy Dashboard**: every interval reading is injected into HA's long-term statistics at its own timestamp (13 months backfilled), so the dashboard shows real hourly kWh bars and daily gas bars — not one jump per poll
- **Energy Dashboard Compatible**: Sensors are configured with the correct device class and state class for full Home Assistant Energy Dashboard integration
- **Automatic Service Detection**: The integration detects which services your link contains (electric, gas, or both)

## Installation

### Manual Installation

1. Copy the `custom_components/dte_energy` folder to your Home Assistant `config/custom_components/` directory
2. Restart Home Assistant
3. Add the integration via the UI (see Configuration below)

### HACS Installation (Manual Repository)

1. Open HACS in Home Assistant
2. Click the three dots in the top right corner
3. Select "Custom repositories"
4. Add the repository URL and select "Integration" as the category
5. Install the integration
6. Restart Home Assistant

## Getting Your DTE Usage Link

DTE changed its Green Button sharing process: links are now generated from DTE's **Energy Usage Data** portal, and a single link now includes **both electric and gas** usage for your account.

1. Sign in at [usage.dteenergy.com](https://usage.dteenergy.com) with your DTE Energy account
2. Create (or open) a **usage-data share** — if prompted to choose data, select both electric and gas
3. Copy the share link — it looks like: `https://usagedata.dteenergy.com/link/xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx`

> **Note**: The link grants anyone who has it read access to your usage history. Treat it like a password.

<details>
<summary>Older accounts / legacy process</summary>

Previously, links were generated from [newlook.dteenergy.com](https://newlook.dteenergy.com) under **Usage** > **Usage History** > **Generate Link**, and separate links were issued for electric and gas. Existing single-service links continue to work with this integration.
</details>

## Configuration

1. Go to **Settings** > **Devices & Services**
2. Click **Add Integration**
3. Search for "DTE Energy"
4. Paste your DTE usage data link when prompted
5. The integration detects which services are in the link and creates the matching sensor(s)

If your link contains both electric and gas data, a single entry sets up both meters — no need to add the integration twice.

## Sensors

| Sensor | Created when | Unit | Device Class |
|--------|--------------|------|--------------|
| DTE Electric Meter | link contains electric data | kWh | energy |
| DTE Gas Meter | link contains gas data | ft³ | gas |

For a combined link, each service gets its own device so the meters stay clearly separated in the device registry. If a link later starts returning an additional service, its sensor is added automatically on the next update.

## Energy Dashboard Setup

The integration offers two ways to feed the Energy Dashboard:

**Recommended — imported statistics (full granularity):**

1. Go to **Settings** > **Dashboards** > **Energy**
2. Under **Electricity grid**, click **Add consumption** and switch to the **Statistics** tab
3. Select **DTE Electric usage (hourly)**
4. Under **Gas consumption**, click **Add gas source**, switch to **Statistics**, and select **DTE Gas usage (daily)**

This source injects every Green Button interval at its own timestamp — hourly bars for electric, daily for gas — and backfills up to 13 months of history on first setup. It uses the same mechanism as Tibber/Octopus integrations (external long-term statistics with source `dte_energy`), so you do **not** need an entity history sensor for the dashboard.

**Alternative — the cumulative sensors:** select **DTE Electric Meter** / **DTE Gas Meter** instead. Simpler, but resolution is limited to one change per daily poll. Pick one of the two options per fuel; selecting both double-counts.

When using the imported statistics, costs come from the matching cost series rather than a price field (Home Assistant does not allow price entities or fixed prices on integration-owned statistics): in the same settings, open each source and set **Cost statistic** to **DTE Electric cost** / **DTE Gas cost**. Electric pricing follows the D1.2 time-of-use schedule defined in `rates.py`; update the constants there when DTE's rates change, then clear the two `dte_energy:*_cost` series (Developer Tools → Statistics) to re-price history.

## Data Updates

- Data is fetched once every 24 hours by default
- After each fetch, new interval readings are appended to long-term statistics (resume-safe: a restart continues from the last imported row; rows upsert by timestamp)
- DTE typically updates usage data with a 1-2 day delay
- Historical data (up to 13 months) is available through the Green Button format

## Troubleshooting

### "Cannot connect" error

- Verify the link is correct and hasn't expired
- Make sure the link is accessible from your network (try opening it in a browser)
- Check that the link format matches: `https://usagedata.dteenergy.com/link/...`

### No data appearing

- DTE may take 1-2 days to update usage data
- Check the Home Assistant logs for any error messages
- Verify the link works by opening it directly in a browser (should download an XML/ZIP Green Button file)

### Only one of electric/gas appears

- Check which services your link actually contains by opening it in a browser — a combined feed lists both electric and gas usage points
- If you set up the integration with an old single-service link, re-add it with a new combined share link from [usage.dteenergy.com](https://usage.dteenergy.com)

### Sensor not appearing in Energy Dashboard

- Ensure the sensor has the correct device_class (`energy` for electric, `gas` for gas)
- Check that state_class is `total_increasing`
- Restart Home Assistant after adding the integration

## Technical Details

- **Data Format**: Green Button XML (ESPI/NAESB standard); ZIP-packaged feeds are unpacked automatically
- **Update Interval**: 24 hours (configurable)
- **Statistics Import**: external long-term statistics `dte_energy:electric_usage` (kWh, hourly) and `dte_energy:gas_usage` (ft³, daily), cumulative-sum rows stamped at each reading's UTC start
- **Cost Import**: `dte_energy:electric_cost` and `dte_energy:gas_cost` (USD series) price every reading — electric at the D1.2 time-of-use table (weekdays 11 a.m.–7 p.m. peak; seasons Jun–Oct / Nov–May), gas at a flat per-CCF rate. Home Assistant rejects price entities on integration-owned statistics, so point the Energy Dashboard's *Cost statistic* (`stat_cost`) at these series. Rates live in `rates.py`
- **Units**:
  - Electric: kWh
  - Gas: ft³ (cubic feet)

## Contributing

Contributions are welcome! Please feel free to submit issues or pull requests.

## License

MIT License
