"""Lake region codes for transport silver tables.

Every table with a Canadian geography keeps the source's own label and adds
``region_code`` in CANOE's codes (``CANOEProvince.short()``): AB, BC, MB, NB,
NLLAB, NS, ON, PEI, QC, SK. Territories use YT, NT and NU, and Canada uses CAN.

Composite regions are kept exactly as the source publishes them and are never
folded into a province:

- BCT: British Columbia plus Yukon, Northwest Territories and Nunavut
  (NRCan CEUD ``bct`` files, StatCan 20-10-0021).
- ATL: NRCan's Atlantic total (NB, NLLAB, NS, PEI).

``is_aggregate`` is true for CAN, ATL and BCT, so summing every row of a table
never double-counts.
"""

from __future__ import annotations

import pandas as pd

PROVINCE_NAMES = {
    "Alberta": "AB",
    "British Columbia": "BC",
    "Manitoba": "MB",
    "New Brunswick": "NB",
    "Newfoundland and Labrador": "NLLAB",
    "Nova Scotia": "NS",
    "Ontario": "ON",
    "Prince Edward Island": "PEI",
    "Quebec": "QC",
    "Saskatchewan": "SK",
    "Yukon": "YT",
    "Northwest Territories": "NT",
    "Nunavut": "NU",
    "Canada": "CAN",
    "British Columbia and the Territories": "BCT",
}

# Two-letter postal codes (AFDC) and NRCan's lower-case file codes (CEUD).
POSTAL_CODES = {
    "AB": "AB", "BC": "BC", "MB": "MB", "NB": "NB", "NL": "NLLAB", "NS": "NS",
    "ON": "ON", "PE": "PEI", "QC": "QC", "SK": "SK", "YT": "YT", "NT": "NT", "NU": "NU",
}
NRCAN_CODES = {
    "ab": "AB", "bct": "BCT", "mb": "MB", "nb": "NB", "nl": "NLLAB", "ns": "NS",
    "on": "ON", "pe": "PEI", "qc": "QC", "sk": "SK", "atl": "ATL", "ca": "CAN",
}

# StatCan's two-digit province numbers (the first digits of a census subdivision).
SGC_CODES = {
    "10": "NLLAB", "11": "PEI", "12": "NS", "13": "NB", "24": "QC", "35": "ON",
    "46": "MB", "47": "SK", "48": "AB", "59": "BC", "60": "YT", "61": "NT", "62": "NU",
}

AGGREGATES = {"CAN", "ATL", "BCT"}


def code_for_name(label: object) -> str | None:
    """Region code for a published full name, ignoring surrounding whitespace."""
    if not isinstance(label, str):
        return None
    return PROVINCE_NAMES.get(label.strip())


def codes_for_names(labels: pd.Series) -> pd.Series:
    return labels.map(code_for_name)


def is_aggregate(codes: pd.Series) -> pd.Series:
    return codes.isin(AGGREGATES)


def province_in_label(label: object) -> str | None:
    """Province named at the end of a label such as "Calgary, Alberta" or
    "Rest of Ontario, origin of shipments". Returns None when none or several match."""
    if not isinstance(label, str):
        return None
    text = label.strip()
    for suffix in (", origin of shipments", ", destination of shipments", " part"):
        if text.endswith(suffix):
            text = text[: -len(suffix)]
    exact = code_for_name(text)
    if exact:
        return exact
    if text.startswith("Rest of "):
        return code_for_name(text[len("Rest of "):])
    if "," in text:
        tail = text.rsplit(",", 1)[1].strip()
        if "/" in tail:
            return None  # e.g. "Ontario/Quebec": spans two provinces
        return code_for_name(tail)
    return None
