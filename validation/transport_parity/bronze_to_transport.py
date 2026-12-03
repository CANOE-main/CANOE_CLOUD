"""Fill a throwaway canoe-transportation copy with this lake's bronze files.

Used to build the reference for test_parity.py in this folder: after this runs,
`uv run python src/build_transport.py --scenario config/scenarios/default.yaml` in the
copy builds offline from bronze, and its inputs/1_interim is CANOE_TRANSPORT_INTERIM.
File names follow transport's cache layout at commit 01735f1.

Usage: python validation/transport_parity/bronze_to_transport.py <CANOE_CLOUD folder> <transport copy>
Reads only the lake; writes only inside the transport copy.
"""
import json
import shutil
import sys
import zipfile
from pathlib import Path

import duckdb

lake, tv = Path(sys.argv[1]), Path(sys.argv[2])
cache = tv / "inputs" / "0_cache"
ext = tv / "inputs" / "0_external_models"
man = tv / "inputs" / "0_manual_params"

con = duckdb.connect(str(lake / "data-lake" / "catalog" / "catalog.duckdb"), read_only=True)


def row(source, date=None):
    q = "SELECT file_path FROM bronze_sources WHERE source_name = ?"
    args = [source]
    if date:
        q += " AND collection_date = ?"
        args.append(date)
    q += " ORDER BY collection_date DESC LIMIT 1"
    r = con.execute(q, args).fetchone()
    if not r:
        raise SystemExit(f"no bronze row for {source} {date or ''}")
    return lake / r[0]


copied = []


def put(src, rel):
    dst = cache / rel
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    copied.append(rel)


# NRCan CEUD (provincial + national), 2023
d = row("nrcan_ceud_transport")
for f in d.glob("tran_*_e_*.xls"):
    region = f.name.split("_")[1]
    if region == "atl":
        continue  # transport does not use the combined Atlantic region
    put(f, f"nrcan_ceud_transport/2023_{f.name}")

# Ontario MTO: same file names
for f in row("ontario_mto").glob("*.zip"):
    put(f, f"ontario_vehicle_population/{f.name}")

# StatCan: plain names plus the registered 23100308 snapshot names
d = row("statcan_transport")
for f in d.glob("*-eng.zip"):
    put(f, f"statcan_transport/{f.name}")

def put_metadata(src, rel):
    # Transport caches WDS metadata re-serialized as json.dumps(payload, ensure_ascii=False, indent=2) + "\n";
    # bronze keeps the raw response bytes, so apply the same serialization.
    dst = cache / rel
    dst.parent.mkdir(parents=True, exist_ok=True)
    payload = json.loads(src.read_text(encoding="utf-8"))
    dst.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    copied.append(rel)


for f in d.glob("*-metadata.json"):
    put_metadata(f, f"statcan_transport/{f.name}")
put(d / "23100308-eng.zip", "statcan_transport/23100308-eng-09397af821ad7396.zip")
put_metadata(d / "23100308-metadata.json", "statcan_transport/23100308-metadata-08007a6bbbe9ddb6.json")

# CER Energy Future
for f in row("cer").glob("*.csv"):
    edition = f.stem.rsplit("-", 1)[1]
    put(f, f"cer_energy_future/{edition}/{f.name}")

put(row("atb_transport"), "nlr_atb_autonomie/2024/2024_atb_transportation_data_v1.zip")

iz = row("izev")
for src, rel in [
    ("izev-webstats_fy-2019-20-to-fy-2022-23_en_updated-november-2025.csv", "2025-12-19_fy2019_2022.csv"),
    ("izev-webstats_fy-2023-24_en_updated-november-2025.csv", "2025-12-19_fy2023.csv"),
    ("izev-webstats_fy-2024-25_en_updated-november-2025.csv", "2025-12-19_fy2024.csv"),
]:
    put(iz / src, f"transport_canada_izev/{rel}")

fcr = row("nrcan_fcr")
for src, rel in [
    ("my2012-2026-battery-electric-vehicles.csv", "2026-09-29_battery_electric_2012_2026.csv"),
    ("my2012-2026-plug-in-hybrid-electric-vehicles.csv", "2026-09-29_plug_in_hybrid_2012_2026.csv"),
    ("my1995-2014-fuel-consumption-ratings-5-cycle.csv", "2025-03-03_fuel_consumption_1995_2014.csv"),
    ("my2015-2024-fuel-consumption-ratings.csv", "2026-09-23_fuel_consumption_2015_2024.csv"),
    ("my2025-fuel-consumption-ratings.csv", "2026-10-16_fuel_consumption_2025.csv"),
    ("my2026-fuel-consumption-ratings.csv", "2026-10-16_fuel_consumption_2026.csv"),
]:
    put(fcr / src, f"nrcan_fuel_consumption_ratings/{rel}")

put(row("nhtsa_cafe"), "assorted_sources/nhtsa_cafe_2024_central_analysis_inputs.zip")
put(row("eia_nems"), "assorted_sources/eia_nems_1bfbb2af_trnhdvx.xlsx")
put(row("epa_moves"), "assorted_sources/epa_moves6_420r26010.pdf")
put(row("gcam"), "assorted_sources/jgcri_gcam_11e128fb_UCD_trn_data_CORE.csv")
ep = row("epri_regen")
put(ep / "transportation.html", "assorted_sources/epri_us_regen_v2025_transportation-013a3bdc3d32.html")
put(ep / "transportation.html-D61TmitO.js", "assorted_sources/epri_us_regen_v2025_transportation_payload-20c894bbed65.js")
faa = row("faa")
for f in faa.glob("*.pdf"):
    put(f, f"assorted_sources/{f.name}")
put(row("fueleconomy"), "fueleconomy_vehicles/2026-09-29_vehicles-5aedc6ba26b38ffb.csv.zip")
put(row("dunsky"), "dunsky/charging_infrastructure_2024-e4592af54437-6a161a37a46f2894.html")
# AFDC: public snapshot from the latest row; medium/heavy from 2026-11-22 (transport's pins)
put(row("afdc") / "canada_public_2025-12-31.json", "afdc/canada_public_2025-12-31-95409c1676f1.json")
old = row("afdc", "2026-11-22")
put(old / "canada_mhdv_accessible_2025-12-31.json", "afdc/canada_mhdv_accessible_2025-12-31-3639671255e8.json")
put(old / "canada_mhdv_accessible_2026-11-14.json", "afdc/canada_mhdv_accessible_2026-11-14-a88d8e558b03.json")
nh = row("nhts")
for f in nh.iterdir():
    put(f, f"nhts/2022_v2_1/{f.name}")

# External models and manual parameters: replace the repo copies with bronze
replaced = []
for source, target in [
    ("anl_autonomie", ext / "anl_autonomie_2022"),
    ("greet", ext / "R&D GREET2025_Rev1"),
    ("greet_vehicle_cycle", ext / "greet_vehicle_cycle_results"),
]:
    shutil.rmtree(target)
    with zipfile.ZipFile(row(source)) as z:
        z.extractall(ext)
    replaced.append(target.name)
shutil.rmtree(ext / "ramp_mobility" / "results")
for f in (ext / "ramp_mobility").glob("*.json"):
    f.unlink()
with zipfile.ZipFile(row("ramp_profiles")) as z:
    z.extractall(ext)
replaced.append("ramp_mobility/results + manifests")
omega = ext / "epa_omega_ldv_range_extract" / "ldv_central_2022_plug_in.csv"
shutil.copy2(row("epa_omega"), omega)
replaced.append(omega.name)
for source in ("transport_manual_chargers", "transport_manual_cost_invest", "transport_manual_cost_variable",
               "transport_manual_efficiency", "transport_manual_lifetimes", "transport_manual_capacity_to_activity"):
    path = row(source)
    shutil.copy2(path, man / path.name)
    replaced.append(path.name)

print(f"cache files: {len(copied)}")
print("replaced from bronze:", ", ".join(replaced))
