# CANOE Data Lake (`canoe_lake`)

This package is a standalone Data Lake ingestion and transformation framework for the CANOE project. It acts as a decoupled pipeline that pulls data from external APIs and HTML endpoints into a local **Bronze** folder, processes that data into a clean **Silver** Parquet layer, and registers the datasets in a DuckDB catalog.

The broader CANOE ecosystem models consume this processed Parquet data at runtime.

## Installation

Ensure you have your environment set up with `requirements.txt` from the parent repository:
```bash
pip install -r ../requirements.txt
```

## Configuration & Setup

1. Copy `.env.example` to `.env` in the root repository.
2. Provide your API keys inside `.env` (`EIA_API_KEY`, `CODERS_API_KEY`, `RNINJA_API_KEY`).
3. You can configure target extraction years and release versions in `config.yaml` located in this directory. If missing or incomplete, the ingestors will fallback to defaults.

## Usage

### The Master Script
To execute the entire pipeline end-to-end (initializing the catalog, ingesting Bronze data, and building Silver data):
```bash
python run_all.py
```

### The CLI
You can also run specific pieces of the architecture individually via the `canoe-lake` CLI:

```bash
# 1. Initialize the catalog (applies SQL migrations)
canoe-lake catalog init

# 2. Ingest a specific Bronze source (e.g., eia, statcan, oedi_stock)
canoe-lake bronze ingest eia

# 3. Build a specific Silver dataset (e.g., statcan_17100009, atb)
canoe-lake silver build atb
```

## Structure
- `canoe_lake/bronze.py`: Core logic for fetching API payloads.
- `canoe_lake/silver.py`: Core logic for saving Parquet and registering schemas.
- `canoe_lake/catalog.py`: DuckDB connection state and migrations.
- `canoe_lake/ingestors.py`: All `@register_ingestor` definitions for data sources.
- `canoe_lake/transformers.py`: All `@register_silver` transformations mapping Bronze to Silver.
- `migrations/01_initial.sql`: The primary schema definition for the Data Lake DuckDB Catalog.

## Transportation sector sources (bronze)
These ingestors download the raw files that canoe-transportation uses (see its `config/sources.yaml`). Their silver tables are described in the next section. URLs and pinned checksums live in `config.yaml`. If a download does not match its pinned sha256, md5 or byte count, the ingest fails and nothing is catalogued.

| Code | Publisher and dataset |
|---|---|
| `nrcan_ceud_transport` | NRCan CEUD Transportation tables, each province separately (AB, BCT, MB, NB, NL, NS, ON, PE, QC, SK), NRCan's combined Atlantic region (ATL) and Canada |
| `nrcan_fcr` | NRCan Fuel Consumption Ratings |
| `dunsky` | Dunsky EV Charging Infrastructure for Canada (NRCan report page, pinned copy from Library and Archives Canada's web archive) |
| `statcan_transport` | StatCan 20-10-0021, 20-10-0025, 23-10-0308, 34-10-0254, 23-10-0142 (WDS ZIP and metadata) |
| `ontario_mto` | Ontario MTO vehicle population ZIPs |
| `izev` | Transport Canada iZEV incentive records |
| `atb_transport` | NLR Transportation ATB |
| `afdc` | AFDC Canadian electric charging stations (`NLR_API_KEY`, default `DEMO_KEY`) |
| `nhtsa_cafe` | NHTSA CAFE 2024 Central Analysis inputs |
| `nhts` | FHWA NHTS 2022 public-use data |
| `faa` | FAA Economic Values, sections 3 and 4 |
| `fueleconomy` | FuelEconomy.gov vehicles.csv.zip |
| `eia_nems` | EIA NEMS trnhdvx.xlsx (pinned commit) |
| `epa_moves` | EPA MOVES6 population and activity report |
| `gcam` | JGCRI GCAM UCD_trn_data_CORE.csv (pinned commit) |
| `epri_regen` | EPRI US-REGEN v2025 transportation page and data module |
| `hatch` | HATCH technology growth evidence (Zenodo) |
| `eafo` | EAFO Norway fleet and registrations (pins set by CANOE_CLOUD) |

Pin notes (canoe-transportation's 2026-11 update re-pinned several sources):
- `nrcan_ceud_transport`: every provincial and national table is pinned. NRCan's combined Atlantic region (`atl`) is not used by transport, so its 17 tables are downloaded unpinned.
- `atb_transport`, `fueleconomy`, `epri_regen` (page and data module): pinned to transport's current values.
- `dunsky`: the live page changes with each site cache refresh, so the pinned copy is downloaded from Library and Archives Canada's web archive.
- `afdc`: transport re-pinned the public 2025-12-31 snapshot. The two medium/heavy-vehicle snapshots are pinned by CANOE_CLOUD (2026-11-27); their values match transport's old pins apart from the new `ev_power_sharing` field. The 2026-11-14 snapshot uses AFDC's live endpoint, so it will drift again.
- `statcan_transport`: the 23-10-0308 ZIP and WDS metadata JSON are both pinned. Bronze keeps the raw metadata response, and the pin is checked against transport's serialization of it (`json.dumps(..., ensure_ascii=False, indent=2)`), which is how transport caches it.
- `eafo`: pinned by CANOE_CLOUD to the 2026-11-27 CSVs, because EAFO replaced the files transport pinned and keeps no old versions. The page HTML is not pinned, as it carries per-request tokens. EAFO updates the current year's rows (and has restated fleet history), so expect these pins to go stale.
- The iZEV data dictionary PDF has no pin; transport does not download it.

CER Canada's Energy Future is covered by the `cer` ingestor. Sources that cannot be downloaded (GREET, Autonomie/BEAN, RAMP charging profiles, EPA OMEGA extract and reviewed manual values) go through `bronze register-manual`. Each of transport's reviewed manual parameter files is its own source: `transport_manual_chargers`, `transport_manual_cost_invest`, `transport_manual_cost_variable`, `transport_manual_efficiency`, `transport_manual_lifetimes` and `transport_manual_capacity_to_activity` (transport's own assumption, with no external citation).

## Transportation sector silver
The transport silver transformers live in `canoe_lake/canoe_lake/transport/`, one module per source family, and their parsing rules are in `canoe_lake/transport_silver.yaml`. They port the parsing half of canoe-transportation's `src/fetching/` normalizers (at commit 01735f1), so silver matches what transport reads, but they keep the whole source: transport's scenario filters (regions, years, selected rows) and its modelling steps (aggregations, mappings to model classes, derived efficiencies) are left to consumers.

Conventions:
- Table names follow the source, as in the other sectors (for example `nrcan_ceud`, `statcan_23100308`).
- Regions are written only as codes listed in `regions.OUTPUT_CODES`: CANOE's province codes (AB, BC, MB, NB, NLLAB, NS, ON, PEI, QC, SK, from `CANOEProvince.short()`), ATL for NRCan's Atlantic total, and YT, NT, NU and CAN, which CANOE does not read but which are kept. Where a source label only names a province, silver keeps the code, not the long name. "British Columbia and the Territories" (NRCan's `bct` files, StatCan 20-10-0021) is written as BC, as canoe-transportation and CANOE treat it. `is_aggregate` is true for CAN and ATL, so summing every row of a table would double-count.
- If a bronze file no longer has the structure its parser expects (a missing column, file or label), the transformer raises `TransportSilverError` instead of writing silver.

Tests: `tests/test_transport_silver.py` runs each parser on small hand-made inputs. It needs nothing but this package.

Silver tables:

| Silver table(s) | Bronze source | Contents |
|---|---|---|
| `transport_manual_*` | the six manual sources | Each file as published, with numeric columns typed and citation text unchanged |
| `bea_deflator` | `bea_deflator` | US GDP implicit price deflator by year, from the registered ALFRED vintage |
| `fueleconomy_vehicles` | `fueleconomy` | Every column of FuelEconomy.gov `vehicles.csv` |
| `epa_omega_baseline` | `epa_omega` | The registered OMEGA plug-in baseline extract, with typed row ids and sales |
| `gcam_ucd_transport` | `gcam` | The whole GCAM UCD transport table in long form (transport uses Canadian motorcycles only) |
| `izev_incentives` | `izev` | Every iZEV incentive record from all fiscal-year files, with recipient and dealership region codes |
| `nhtsa_cafe_survival` | `nhtsa_cafe` | NHTSA CAFE LDV survival rates by age and class |
| `eia_nems_scrappage` | `eia_nems` | EIA NEMS heavy-truck scrappage rates by age and class |
| `nhts_households`, `nhts_persons`, `nhts_trips`, `nhts_vehicles`, `nhts_long_distance` | `nhts` | Every column of the NHTS 2022 public-use tables |
| `hatch_observations_original`, `hatch_observations_extended`, `hatch_growth_rates_original`, `hatch_growth_characteristics_extended` | `hatch` | HATCH observations in long form over each series' observed years, and the published growth estimates |
| `eafo_norway` | `eafo` | Norway fleet, registrations and their shares by vehicle class and powertrain |
| `nrcan_ceud` | `nrcan_ceud_transport` | Every CEUD transportation table (provinces, ATL and Canada) in long form; `nrcan_region` keeps NRCan's file code, so `bct` rows (written as BC) can be told apart |
| `nrcan_fcr_*` | `nrcan_fcr` | Each Fuel Consumption Ratings file as published, with typed model years |
| `statcan_20100021`, `statcan_20100025`, `statcan_20100025_subprovincial`, `statcan_23100142`, `statcan_23100308`, `statcan_34100254` | `statcan_transport` | Every row of each table, with scaled values, `geo_level` and region codes. 20-10-0025 is split at province level (the part below is 8.1 million rows) |
| `atb_transport_*` | `atb_transport` | Every table in the 2024 ATB archive except the 258 MB `vehicles_fuels.csv` join |
| `anl_bean_coefficients` | `anl_autonomie` | BEAN MD/HD maintenance coefficients |
| `afdc_stations_*` | `afdc` | One table per AFDC snapshot, every station field, with reconciled EVSE port counts |
| `greet_vehicle_cycle_*` | `greet_vehicle_cycle` | The registered GREET result bank (gases, combined-CO2 exclusions, cases), checked against its manifest |
| `ramp_profiles_nhts2022`, `ramp_profiles_tts2016`, `ramp_profiles_runs` | `ramp_profiles` | Minute-level RAMP-mobility charging (per strategy), mobility power and active drivers, and run metadata |
| `dunsky_report_tables`, `dunsky_report_cells` | `dunsky` | Every table in the Dunsky report page, span-expanded, one row per cell |
| `ontario_mto_report_1` to `_5`, `ontario_mto_report_a` | `ontario_mto` | Every Ontario vehicle population report for every edition in bronze, all vehicle classes |
| `epri_regen` | `epri_regen` | Every chart on the US-REGEN v2025 transportation page, every vehicle type, in long form |
| `epa_moves_survival` | `epa_moves` | MOVES6 Table C-1 survival rates by age, all four vehicle classes |
| `faa_economic_values` | `faa` | Every All Aircraft column of FAA Tables 3-6, 3-7, 3-9, 3-10, 4-7 and 4-8 |
