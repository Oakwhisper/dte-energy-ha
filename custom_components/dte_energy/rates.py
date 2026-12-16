"""DTE rate table used to price usage statistics.

Values are the MPSC-approved variable per-kWh charges (capacity +
non-capacity power supply + distribution + delivery surcharges), excluding
fixed monthly fees, credits, taxes and the PSCR surcharge (~<1 c/kWh).

Rate schedule D1.2 "Time of Day 11 a.m. - 7 p.m.":
  Peak      weekdays 11:00-18:59 local time
  Off-peak  all other hours
  Seasons   Jun 1 - Oct 31 (summer) / Nov 1 - May 31 (winter)

To change plans or update figures, edit the constants here. Already
imported cost rows keep their old pricing; to re-price history, delete the
``dte_energy:electric_cost`` / ``dte_energy:gas_cost`` series (Developer
Tools -> Statistics, or recorder clear_statistics) and let the next refresh
re-import.
"""

from __future__ import annotations

from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal

# D1.2 all-in variable rates in USD per kWh (effective March 5, 2026).
ELECTRIC_WINTER_PEAK = 0.24374
ELECTRIC_WINTER_OFF = 0.15934
ELECTRIC_SUMMER_PEAK = 0.26894
ELECTRIC_SUMMER_OFF = 0.16144

# Peak window: weekdays 11 a.m. to 7 p.m. (hour 11 inclusive, 19 exclusive).
PEAK_START_HOUR = 11
PEAK_END_HOUR = 19
PEAK_MONTHS = frozenset({6, 7, 8, 9, 10})  # Jun 1 - Oct 31

# DTE gas tariff, USD per CCF (1 CCF = 100 ft3), from the customer's bill.
GAS_PRICE_PER_CCF = 0.95012
GAS_PRICE_PER_CUBIC_FOOT = GAS_PRICE_PER_CCF / 100.0


def is_electric_peak(when: datetime) -> bool:
    """Return True if the local-time timestamp falls in D1.2 peak hours."""
    return (
        when.weekday() < 5  # Mon-Fri
        and PEAK_START_HOUR <= when.hour < PEAK_END_HOUR
    )


def electric_price_per_kwh(when: datetime) -> float:
    """D1.2 price (USD/kWh) for a local-time datetime."""
    peak = is_electric_peak(when)
    if when.month in PEAK_MONTHS:
        return ELECTRIC_SUMMER_PEAK if peak else ELECTRIC_SUMMER_OFF
    return ELECTRIC_WINTER_PEAK if peak else ELECTRIC_WINTER_OFF


def electric_cost(kwh: float, when: datetime) -> float:
    """Round-cent cost of *kwh* at the D1.2 rate for *when*."""
    cost = Decimal(str(kwh)) * Decimal(str(electric_price_per_kwh(when)))
    return float(cost.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP))


def gas_cost(cubic_feet: float) -> float:
    """Round-cent cost of *cubic_feet* of gas."""
    cost = Decimal(str(cubic_feet)) * Decimal(str(GAS_PRICE_PER_CUBIC_FOOT))
    return float(cost.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP))
