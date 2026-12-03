"""Region codes for transport silver tables.

Silver writes regions only as codes in ``OUTPUT_CODES``:

- CANOE's province codes (``CANOEProvince.short()`` in CANOE's
  ``src/canoe/common/provinces.py``): AB, BC, MB, NB, NLLAB, NS, ON, PEI, QC, SK.
- ATL for NRCan's Atlantic total, which CANOE also uses.
- YT, NT, NU and CAN for the territories and Canada. CANOE has no regions for
  these, so it does not read them, but the rows are kept.

Sources spell regions in several ways; each ``FROM_*`` table below translates one
spelling into an output code, and an import-time check makes sure every translation
lands on an allowed code.

"British Columbia and the Territories" (NRCan's ``bct`` files, StatCan 20-10-0021)
becomes BC, as canoe-transportation and CANOE both treat it; strictly it also covers
the three territories.

``is_aggregate`` is true for CAN and ATL, so summing every row of a table never
double-counts.
"""

from __future__ import annotations

import pandas as pd

# --- Output: the only codes silver writes --------------------------------------------

CANOE_CODES = ("AB", "BC", "MB", "NB", "NLLAB", "NS", "ON", "PEI", "QC", "SK")
OTHER_CODES = ("ATL", "YT", "NT", "NU", "CAN")  # ATL is CANOE's; the others are not CANOE regions
OUTPUT_CODES = CANOE_CODES + OTHER_CODES
AGGREGATES = {"CAN", "ATL"}

# --- Input: how each source spells a region -------------------------------------------

# Full names (StatCan, iZEV), matched after trimming surrounding spaces.
FROM_FULL_NAME = {
    "Alberta": "AB",
    "British Columbia": "BC",
    "British Columbia and the Territories": "BC",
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
}

# Two-letter postal codes (AFDC).
FROM_POSTAL = {
    "AB": "AB", "BC": "BC", "MB": "MB", "NB": "NB", "NL": "NLLAB", "NS": "NS",
    "ON": "ON", "PE": "PEI", "QC": "QC", "SK": "SK", "YT": "YT", "NT": "NT", "NU": "NU",
}

# NRCan's lower-case file codes (CEUD ``tran_{code}_e_{table}.xls``).
FROM_NRCAN_FILE = {
    "ab": "AB", "bct": "BC", "mb": "MB", "nb": "NB", "nl": "NLLAB", "ns": "NS",
    "on": "ON", "pe": "PEI", "qc": "QC", "sk": "SK", "atl": "ATL", "ca": "CAN",
}

# StatCan's two-digit province numbers (the first digits of a census subdivision).
FROM_STATCAN_NUMBER = {
    "10": "NLLAB", "11": "PEI", "12": "NS", "13": "NB", "24": "QC", "35": "ON",
    "46": "MB", "47": "SK", "48": "AB", "59": "BC", "60": "YT", "61": "NT", "62": "NU",
}

_INPUTS = {"FROM_FULL_NAME": FROM_FULL_NAME, "FROM_POSTAL": FROM_POSTAL,
           "FROM_NRCAN_FILE": FROM_NRCAN_FILE, "FROM_STATCAN_NUMBER": FROM_STATCAN_NUMBER}
for _name, _table in _INPUTS.items():
    _unknown = sorted(set(_table.values()) - set(OUTPUT_CODES))
    if _unknown:
        raise ValueError(f"{_name} maps to codes outside OUTPUT_CODES: {_unknown}")


def code_for_name(label: object) -> str | None:
    """Region code for a published full name, ignoring surrounding whitespace."""
    if not isinstance(label, str):
        return None
    return FROM_FULL_NAME.get(label.strip())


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
