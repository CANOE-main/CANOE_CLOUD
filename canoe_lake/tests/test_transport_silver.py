"""Fixture tests for the transport silver parsers. They use small hand-made inputs, so
they run anywhere, without the lake or canoe-transportation."""

import io
import json
import zipfile

import numpy as np
import pandas as pd
import pytest

from canoe_lake.transport import (afdc, atb, dunsky, epri, manual, model_outputs, nrcan, ontario, pdf_tables,
                                  regions, research, statcan, tables, workbooks)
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


# --- Plain tables ---------------------------------------------------------------------

IZEV_COLUMNS = ["Incentive Request Date", "Month and Year", "Government of Canada Fiscal Year (FY)", "Calendar Year",
                "Dealership Province/Territory", "Dealership Postal Code", "Purchase or Lease", "Vehicle Year",
                "Vehicle Make", "Vehicle Model", "Vehicle Make and Model",
                "Battery, Plug-in Hybrid, or Fuel Cell EV (BEV, PHEV or FCEV)",
                "BEV/PHEV/FCEV - Battery ≥ 15kWh or electric range ≥ 50km",
                "Battery/Electric Range Criteria Pre/Since 2022-04-25", "Eligible Incentive Amount (in dollars)",
                "Individual or Organization (Recipient)", "Recipient Province/Territory", "Country"]


def test_izev_keeps_repeats_drops_blank_rows_and_codes_provinces(tmp_path):
    row = ["2024-04-01", "April 2024", "2024-25", "2024", "Prince Edward Island", "C1A 1A1", "Purchase", "2024",
           "Tesla", "Model 3", "Tesla Model 3", "BEV", "YES", "BEV", "5,000", "Individual",
           "Newfoundland and Labrador", "Canada"]
    lines = [",".join(f'"{v}"' for v in IZEV_COLUMNS), ",".join(f'"{v}"' for v in row),
             ",".join(f'"{v}"' for v in row), "," * (len(row) - 1)]
    (tmp_path / "izev-webstats_fy-2024-25.csv").write_text("\n".join(lines) + "\n", encoding="utf-8-sig")
    frame = tables.read_izev(tmp_path)
    assert len(frame) == 2
    assert frame["recipient_region_code"].tolist() == ["NLLAB", "NLLAB"]
    assert frame["dealership_region_code"].tolist() == ["PEI", "PEI"]
    assert frame["source_row"].tolist() == [2, 3]


def test_gcam_keeps_identical_repeats_and_rejects_conflicts(tmp_path):
    header = "UCD_region,UCD_sector,mode,size.class,UCD_technology,UCD_fuel,variable,unit," + ",".join(
        str(y) for y in range(2005, 2101, 5))
    row = "Japan,Passenger,LDV_4W,All,All,All,speed,km/hr," + ",".join(["47"] * 20)
    comments = "# a\n# b\n# c\n# d\n# ----------\n"
    path = tmp_path / "ucd.csv"
    path.write_text(comments + header + "\n" + row + "\n" + row + "\n")
    long = tables.read_gcam(path)
    assert len(long) == 40 and long.source_row.unique().tolist() == [7, 8]
    path.write_text(comments + header + "\n" + row + "\n" + row.replace(",47", ",48", 1) + "\n")
    with pytest.raises(TransportSilverError, match="conflicting"):
        tables.read_gcam(path)


def test_bea_deflator(tmp_path):
    path = tmp_path / "bea.csv"
    path.write_text("observation_date,A191RD3A086NBEA_20240425\n2017-01-01,100.0\n2018-01-01,102.3\n")
    frame = tables.read_bea_deflator(path)
    assert frame.year.tolist() == [2017, 2018] and frame.deflator.tolist() == [100.0, 102.3]


# --- Workbook ranges ------------------------------------------------------------------

def test_eia_nems_reads_the_configured_range(tmp_path, monkeypatch):
    from openpyxl import Workbook

    spec = {"worksheet": "trnhdv", "source_range": "A1:B3", "age_header": "SCRAP(IAGE,ICLS)",
            "class_columns": {"B": "Cls 3"}, "expected_ages": {"start": 1, "end": 2}, "unit": "fraction"}
    monkeypatch.setattr(workbooks, "rules", lambda name: spec)
    book = Workbook()
    sheet = book.active
    sheet.title = "trnhdv"
    for row in (["SCRAP(IAGE,ICLS)", "Cls 3"], [1, 0.01], [2, 0.02]):
        sheet.append(row)
    path = tmp_path / "trnhdvx.xlsx"
    book.save(path)
    frame = workbooks.read_eia_nems(path)
    assert frame.annual_scrappage_rate.tolist() == [0.01, 0.02]
    assert frame.source_cell.tolist() == ["B2", "B3"]
    sheet["A3"] = 3
    book.save(path)
    with pytest.raises(TransportSilverError, match="age coverage"):
        workbooks.read_eia_nems(path)


# --- Research evidence ----------------------------------------------------------------

def test_eafo_long_form(tmp_path):
    folder = tmp_path / "2026-11-27" / "eafo"  # silver reads the snapshot year from the bronze date
    folder.mkdir(parents=True)
    for suffix in ("m1", "n1", "n2_n3"):
        for stem in ("fleet_{}_total_number", "af_percentage_total_fleet_{}", "new_registrations_{}",
                     "market_share_new_registrations_{}"):
            (folder / (stem.format(suffix) + ".csv")).write_text(
                "YEAR,BEV,PHEV,H2,LPG,CNG,LNG\n2025,10,5,,,1,\n2026,12,6,,,1,\n")
    frame = research.read_eafo(folder)
    assert len(frame) == 3 * 4 * 6 * 2
    assert set(frame.unit) == {"percent", "vehicles"}
    assert frame.loc[frame.year.eq(2026), "complete_year"].eq(False).all()
    with pytest.raises(TransportSilverError, match="dated bronze folder"):
        research.read_eafo(tmp_path)


# --- NRCan CEUD -----------------------------------------------------------------------

def test_ceud_table_long_form_with_group_headers():
    raw = pd.DataFrame({
        "Unnamed: 0": [None] * 6,
        "Unnamed: 1": ["Energy Use by Energy Source (PJ)", "Gasoline", "Diesel¹", "GHG Emissions", None,
                       "Cars Activity"],  # a blank label row ends the group
        "2000": [None, 1.5, 2.0, 9.0, None, 3.0],
        "2001": [None, 1.6, "n.a.", 9.1, None, 3.1],
    })
    spec = {"label_column_fallback_index": 1, "drop_columns_if_present": ["Unnamed: 0"],
            "null_labels": ["nan", "n.a.", "na"], "remove_label_characters": "¹²³",
            "allowed_label_characters": "- /()|%", "drop_raw_series_pattern": "Shares|GHG",
            "group_header_value_rows": {}, "table_label_prefix_markers": ["Activity", "Energy Use by Energy Source"]}
    long = nrcan.normalize_ceud_table(raw, table_id=20, table_label="Cars", spec=spec)
    series = long.drop_duplicates("raw_series")["raw_series"].tolist()
    assert series == ["Cars|Energy Use by Energy Source (PJ)|Gasoline", "Cars|Energy Use by Energy Source (PJ)|Diesel",
                      "Cars|Cars Activity"]
    assert len(long) == 5  # the "n.a." cell is dropped
    assert long.loc[long.raw_series.str.endswith("Gasoline"), "unit"].iloc[0] == "PJ"


# --- StatCan --------------------------------------------------------------------------

def test_statcan_table_codes_regions_and_levels(tmp_path):
    rows = [
        ["2020", "Canada", "2021A000011124", "Gasoline", "Passenger cars", "Number of vehicles"],
        ["2020", "Ontario ", "2021A000235", "Gasoline", "Passenger cars", "Number of vehicles"],
        ["2020", "Ajax", "2016A00053518005", "Gasoline", "Passenger cars", "Number of vehicles"],
        ["2020", "Toronto, Ontario", "2016S0503535", "Gasoline", "Passenger cars", "Number of vehicles"],
    ]
    frame = pd.DataFrame(rows, columns=["REF_DATE", "GEO", "DGUID", "Fuel type", "Vehicle type", "Statistics"])
    frame["UOM"], frame["SCALAR_FACTOR"], frame["VALUE"] = "Units", "thousands", [5.0, 2.0, 0.1, 1.0]
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("20100025.csv", frame.to_csv(index=False))
    (tmp_path / "20100025-eng.zip").write_bytes(buffer.getvalue())
    split = statcan.read_split_by_level(tmp_path, "20-10-0025-01", "statcan_20100025")
    top, below = split["statcan_20100025"], split["subprovincial"]
    assert top.region_code.tolist() == ["CAN", "ON"] and "geography" not in top  # names replaced by codes
    assert top.is_aggregate.tolist() == [True, False]
    assert below.geo_level.tolist() == ["census_subdivision", "metro_or_urban_area"]
    assert below.region_code.tolist() == ["ON", "ON"]
    assert top.scaled_value.tolist() == [5000.0, 2000.0]


# --- ATB ------------------------------------------------------------------------------

def test_atb_vmt_mdhd_is_unpivoted_by_age():
    wide = pd.DataFrame({"vehicle_weight_category": ["Medium/Heavy Duty"], "vehicle_class": ["Class 8"],
                         "notes": [""], "reference": ["x"], "0": [100.0], "1": [90.0]})
    long = atb._vmt_mdhd(wide)
    assert long.year_index.tolist() == [0, 1] and long.vmt_mi.tolist() == [100.0, 90.0]
    with pytest.raises(TransportSilverError, match="contiguous"):
        atb._vmt_mdhd(wide.rename(columns={"1": "2"}))


# --- AFDC -----------------------------------------------------------------------------

def _station(station_id, state, l2, dc):
    return {"id": station_id, "country": "CA", "fuel_type_code": "ELEC", "status_code": "E", "access_code": "public",
            "state": state, "maximum_vehicle_class": None, "ev_other_evse": None, "ev_level1_evse_num": None,
            "ev_level2_evse_num": l2, "ev_dc_fast_num": dc, "ev_connector_types": ["J1772"]}


def test_afdc_reconciles_ports(tmp_path):
    payload = {"total_results": 2, "warnings": [], "fuel_stations": [_station(2, "NL", 2, None), _station(1, "ON", 1, 3)],
               "station_counts": {"fuels": {"ELEC": {"total": 6, "stations": {"total": 2}}}}}
    (tmp_path / "canada_public_2025-12-31.json").write_text(json.dumps(payload))
    table = afdc.read_afdc(tmp_path)["public_2025_12_31"]
    assert table.station_id.tolist() == [1, 2]
    assert table.region_code.tolist() == ["ON", "NLLAB"]
    assert table.charging_ports.tolist() == [4, 2]
    payload["station_counts"]["fuels"]["ELEC"]["total"] = 7
    (tmp_path / "canada_public_2025-12-31.json").write_text(json.dumps(payload))
    with pytest.raises(TransportSilverError, match="reconcile"):
        afdc.read_afdc(tmp_path)


# --- Registered model outputs ---------------------------------------------------------

def test_greet_bank_must_match_its_manifest(tmp_path, monkeypatch):
    import hashlib

    monkeypatch.setattr(model_outputs, "rules", lambda name: {
        "root": "bank", "tables": {"gases": "gases.csv", "excluded_combined_co2": "excluded.csv", "cases": "cases.csv"}})
    files = {
        "gases.csv": b"family,powertrain,phev_range_miles,bev_range_miles,source_value\r\n"
                     b"ldv,bev,35,150,2.5\r\nldv,icev,35,150,1.0\r\n",
        "excluded.csv": b"source_value\r\n1.0\r\n",
        "cases.csv": b"case_id\r\n0\r\n",
    }
    manifest = {"files": {name: hashlib.sha256(content).hexdigest() for name, content in files.items()}}
    path = tmp_path / "bank.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("bank/manifest.json", json.dumps(manifest))
        for name, content in files.items():  # stored with LF line endings, as a checkout might
            archive.writestr(f"bank/{name}", content.replace(b"\r\n", b"\n"))
    gases = model_outputs.read_greet(path)["gases"]
    assert gases.range_miles.tolist() == [150, 0]
    manifest["files"]["cases.csv"] = "0" * 64
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("bank/manifest.json", json.dumps(manifest))
        for name, content in files.items():
            archive.writestr(f"bank/{name}", content)
    with pytest.raises(TransportSilverError, match="manifest"):
        model_outputs.read_greet(path)


# --- Dunsky ---------------------------------------------------------------------------

def test_dunsky_expands_spans(tmp_path):
    html = ("<html><body>"
            + "".join(f'<table id="{t}"><caption>Table {t}</caption><tr><td>x</td></tr></table>'
                      for t in ("t12", "t19", "t21", "t430", "t31", "t38", "t44"))
            + '<table id="t6"><caption>Table 6. Needs</caption><thead><tr><th>Scenario</th><th>2025</th></tr></thead>'
              '<tr><td rowspan="2">Base</td><td>6,200</td></tr><tr><td>8.0%</td></tr></table></body></html>')
    path = tmp_path / "report.html"
    path.write_text(html, encoding="utf-8")
    cells = dunsky.read_dunsky(path)["cells"]
    t6 = cells[cells.table_id.eq("t6")].pivot(index="row", columns="column", values="text").values.tolist()
    assert t6 == [["Scenario", "2025"], ["Base", "6,200"], ["Base", "8.0%"]]
    values = cells[cells.table_id.eq("t6") & cells.column.eq(1)].set_index("row")
    assert values.loc[1, "value"] == 6200.0 and values.loc[2, "value"] == 8.0
    assert values.loc[2, "value_marker"] == "percent"


# --- Ontario MTO ----------------------------------------------------------------------

def test_ontario_reads_nested_zip_and_skips_french(tmp_path):
    header = "VEHICLE_CLASS\tMAKE\tMODEL\tMODEL-YEAR\tFIT-ACTIVE\tFIT-INACTIVE\tUNFIT\tWRECKED\tOUT-OF-PROV\tSOLD\t" \
             "SUSPENDED\tTEMPORARY\tTOTAL\n"
    report_a = header + "passenger\tACUR\tARL\t2012\t11\t4\t1\t0\t1\t0\t0\t0\t17\n"
    others = {
        "1": "VEHICLE_CLASS\tPLATE-CLASS\tFIT-ACTIVE\tTOTAL\nPASSENGER\tX\t1\t1\n",
        "2": "VEHICLE_CLASS\tFIT-ACTIVE\tTOTAL\nPASSENGER\t1\t1\n",
        "3": "COUNTY\tVEHICLE_CLASS\tFIT-ACTIVE\tTOTAL\nOTTAWA\tPASSENGER\t1\t1\n",
        "4": "WEIGHT_CLASS\tKG_FROM\tKG_TO\tFIT-ACTIVE\tTOTAL\nCOMMERCIAL\t0\t3000\t5\t5\n",
        "5": "VEHICLE_CLASS\tDESCRIPTOR\tVALUE\tFIT-ACTIVE\tTOTAL\nBUS\tYEAR\t2020\t3\t3\n",
    }
    inner = io.BytesIO()
    with zipfile.ZipFile(inner, "w") as archive:
        archive.writestr("2019_Reg_Veh_ReportA_Class&Make&Model&Year.TXT", report_a)
        archive.writestr("2019_Reg_Veh_ReportA_Class&Make&Model&Year - FR.txt", "VÉHICULE\n")
        for number, text in others.items():
            archive.writestr(f"2019_Reg_Veh_Report{number}_x.TXT", text)
    with zipfile.ZipFile(tmp_path / "2019_vehicle_population_data.zip", "w") as outer:
        outer.writestr("VPS.zip", inner.getvalue())
    tables = ontario.read_ontario(tmp_path)
    row = tables["report_a"].iloc[0]
    assert row.VEHICLE_CLASS == "PASSENGER" and row.MODEL_YEAR == 2012 and row.FIT_ACTIVE == 11
    assert row.report_year == 2019 and not row.has_unparsed_number
    assert row.region_code == "ON"
    assert sorted(tables) == ["report_1", "report_2", "report_3", "report_4", "report_5", "report_a"]


# --- EPRI -----------------------------------------------------------------------------

def test_epri_extracts_every_measure(tmp_path):
    (tmp_path / "transportation.html").write_text(
        '<html><head><title>Transportation | US-REGEN Documentation</title>'
        '<link rel="modulepreload" href="/assets/transportation.html-D61TmitO.js"></head></html>')
    js = ('const a=1,p=[{tech:"bev",vintage:2020,car:100,suv:null}],w={measures:{car:{title:"Car",dataUnit:"$"},'
          'suv:{title:"SUV",dataUnit:"$"}}},k=[{Field:"tech",Key:"bev",Name:"BEV"}];'
          + "".join(f'x({{id:"chart{n}",caption:"Chart {n}",chartType:"line",dataSource:p,fieldSource:w,keySource:k,'
                    f'dimensionField:"tech",categoryField:"vintage",valueField:"car"}});' for n in range(1, 5)))
    (tmp_path / "transportation.html-D61TmitO.js").write_text(js)
    frame = epri.read_epri(tmp_path)
    assert len(frame) == 8
    chart1 = frame[frame.chart_id.eq("chart1")].set_index("measure_key")
    assert chart1.loc["car", "value"] == 100.0 and np.isnan(chart1.loc["suv", "value"])
    assert chart1.loc["car", "technology"] == "BEV"


# --- FAA ------------------------------------------------------------------------------

def test_faa_all_aircraft_row():
    table = {"title": "Table 4-7: Costs", "operating_group": "passenger", "aircraft_category": "All Aircraft",
             "required_header_labels": ["Maintenance"], "ordered_columns": ["maintenance", "share", "block_hours"]}
    text = "Table 4-7: Costs Aircraft Category Maintenance Share Hours Wide $1,234.5 12.5% 9,000 " \
           "All Aircraft $2,000 10.0% 50,000 Source: FAA"
    records = pdf_tables._faa_table(text, "4-7", table, "section_4", "YE June 2023")
    assert [(r["column"], r["value"], r["value_kind"]) for r in records] == [
        ("maintenance", 2000.0, "currency"), ("share", 10.0, "percent"), ("block_hours", 50000.0, "number")]
