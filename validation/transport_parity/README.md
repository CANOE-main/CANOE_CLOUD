# Transport silver validation

These checks validate the port of canoe-transportation's source parsing into the lake's
transport silver transformers (`canoe_lake/canoe_lake/transport/`). They check the
port as a whole project, so they live here rather than in the lake package, and the
lake's own test run does not include them.

There are two parts:

- `test_transport_cases.py`: canoe-transportation's own parsing tests, used as a checklist
  and rewritten to call the silver parsers. Each test names the transport test it comes
  from; "Adapted" means silver deliberately differs and the comment says how. These need
  nothing but the lake code.
- `test_parity.py`: runs each silver transformer on the lake's real bronze files and
  compares the result with transport's own normalized output. It skips unless
  `CANOE_TRANSPORT_INTERIM` (and, for the manual files, `CANOE_TRANSPORT_REPO`) is set.

Run both from `canoe_lake/`:

```bash
python -m pytest ../validation/transport_parity
```

## Building the comparison data for `test_parity.py`

1. Copy a canoe-transportation checkout at commit 01735f1 to a throwaway folder.
2. Fill it from the lake's bronze files (this deletes and replaces folders inside the copy, so never point it at a real checkout):
   `python validation/transport_parity/bronze_to_transport.py <CANOE_CLOUD folder> <transport copy>`
3. In the copy, build offline: `uv run python src/build_transport.py --scenario config/scenarios/default.yaml`
4. Set `CANOE_TRANSPORT_INTERIM=<transport copy>/inputs/1_interim` and `CANOE_TRANSPORT_REPO=<transport copy>`.

`test_parity.py` and `bronze_to_transport.py` are tied to canoe-transportation at commit 01735f1
(its file layout and normalized outputs). Once transport is retired they stand as the record of a
one-off check; `test_transport_cases.py` needs only the lake code and keeps working.

Expected differences are mapped in the tests: lake region codes (NLLAB, PEI) against
transport's NL and PE, silver keeping rows and columns that transport filters out, and
NRCan's ATL, which transport does not use. HATCH and EAFO have no comparison here,
because transport's normal build does not produce them; they were compared once with
transport's `normalize_hatch` and `normalize_eafo` on the same bronze files and matched.
