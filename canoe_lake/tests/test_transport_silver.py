"""Fixture tests for the transport silver parsers. They use small hand-made inputs, so
they run anywhere, without the lake or canoe-transportation."""

import pandas as pd
import pytest

from canoe_lake.transport import manual, regions
from canoe_lake.transport.common import TransportSilverError


# --- Regions --------------------------------------------------------------------------

@pytest.mark.parametrize("label,code", [
    ("Ontario", "ON"), ("Newfoundland and Labrador ", "NLLAB"), ("Prince Edward Island", "PEI"),
    ("British Columbia and the Territories", "BC"), ("Canada", "CAN"), ("Yukon", "YT"), ("Nowhere", None),
])
def test_code_for_name(label, code):
    assert regions.code_for_name(label) == code


@pytest.mark.parametrize("label,code", [
    ("Calgary, Alberta, origin of shipments", "AB"), ("Rest of Ontario, destination of shipments", "ON"),
    ("Campbellton, New Brunswick part", "NB"), ("Ottawa - Gatineau, Ontario/Quebec", None),
    ("United States and Mexico, origin of shipments", None), ("Abbey", None),
])
def test_province_in_label(label, code):
    assert regions.province_in_label(label) == code


def test_aggregates_are_flagged():
    assert regions.is_aggregate(pd.Series(["CAN", "ATL", "BC", "NLLAB"])).tolist() == [True, True, False, False]


def test_output_codes_are_canoe_codes_plus_the_agreed_extras():
    # CANOEProvince.short() in CANOE's src/canoe/common/provinces.py
    assert set(regions.CANOE_CODES) == {"AB", "BC", "MB", "NB", "NLLAB", "NS", "ON", "PEI", "QC", "SK"}
    assert set(regions.OUTPUT_CODES) - set(regions.CANOE_CODES) == {"ATL", "YT", "NT", "NU", "CAN"}
    for table in (regions.FROM_FULL_NAME, regions.FROM_POSTAL, regions.FROM_NRCAN_FILE, regions.FROM_STATCAN_NUMBER):
        assert set(table.values()) <= set(regions.OUTPUT_CODES)


# --- Manual parameters ----------------------------------------------------------------

def test_manual_file_keeps_text_and_types_numbers(tmp_path):
    path = tmp_path / "cost_variable_multipliers.csv"
    path.write_bytes("﻿category,sub_category,parameter,value,notes,source -> data_source\n"
                     "passenger_rail,all,variable_to_capex_ratio,0.1,From OEO,\"DeCarolis, J. F. (2020)\"\n"
                     .encode("utf-8"))
    frame = manual.read_manual(path, "transport_manual_cost_variable")
    assert frame.columns[0] == "category"  # the byte-order mark is not part of the name
    assert frame.loc[0, "value"] == 0.1
    assert frame.loc[0, "source -> data_source"] == "DeCarolis, J. F. (2020)"


def test_manual_file_rejects_changed_columns(tmp_path):
    path = tmp_path / "x.csv"
    path.write_text("category,sub_category,parameter,value\nrail,all,x,1\n")
    with pytest.raises(TransportSilverError, match="columns"):
        manual.read_manual(path, "transport_manual_cost_variable")
