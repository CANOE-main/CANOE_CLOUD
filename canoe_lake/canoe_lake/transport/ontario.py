"""Ontario MTO vehicle population reports, every edition in the bronze folder.

Each yearly ZIP holds tab-delimited reports 1 to 5 and Report A (class, make, model and
model year; called Report 6 in 2014). Some years nest them in a second ZIP, and 2014 and
2016 also carry French copies, which are skipped. Ported from canoe-transportation's
vehicle_population.read_report_from_zip and normalize_report_a at 01735f1: headers are
canonicalized (FIT-ACTIVE becomes FIT_ACTIVE), text is stripped and upper-cased, and
counts are typed. Unlike transport, every vehicle class and every row is kept; transport's
EPA GVWR binning and age distributions are modelling steps left to consumers.
"""

from __future__ import annotations

import io
import re
import zipfile
from pathlib import Path, PurePosixPath

import pandas as pd

from canoe_lake.transport.common import TransportSilverError, rules

REPORT_MEMBER = re.compile(r"^(?P<year>\d{4})_Reg_Veh_Report(?P<report>[0-9A])_.*\.txt$", re.IGNORECASE)


def _members(path: Path) -> dict[str, bytes]:
    """Every file in the ZIP, looking one level into nested ZIPs."""
    out = {}
    with zipfile.ZipFile(path) as archive:
        for name in archive.namelist():
            if name.endswith("/"):
                continue
            if name.lower().endswith(".zip"):
                with zipfile.ZipFile(io.BytesIO(archive.read(name))) as nested:
                    for inner in nested.namelist():
                        if not inner.endswith("/"):
                            out[f"{name}!{inner}"] = nested.read(inner)
            else:
                out[name] = archive.read(name)
    return out


def _canonical(column: str) -> str:
    return re.sub(r"[^A-Z0-9]+", "_", str(column).strip().upper()).strip("_")


def _read_report(content: bytes, *, text_columns, year: int, member: str) -> pd.DataFrame:
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            text = content.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise TransportSilverError(f"Could not decode {member}")
    raw = pd.read_csv(io.StringIO(text), sep="\t", dtype=str, keep_default_na=False)
    frame = raw.rename(columns={c: _canonical(c) for c in raw.columns})
    if frame.columns.duplicated().any():
        raise TransportSilverError(f"{member} has duplicate columns after canonicalizing")
    unparsed = pd.Series(False, index=frame.index)
    for column in frame.columns:
        values = frame[column].astype(str).str.strip()
        if column in text_columns:
            frame[column] = values.str.upper()
        else:
            numbers = pd.to_numeric(values, errors="coerce")
            unparsed |= numbers.isna() & values.ne("")
            frame[column] = numbers.astype("Int64")
    frame.insert(0, "report_year", year)
    frame.insert(1, "source_member", PurePosixPath(member.split("!")[-1]).name)
    frame.insert(2, "source_row", range(2, len(frame) + 2))
    frame.insert(3, "region_code", "ON")  # every report is for Ontario
    frame["has_unparsed_number"] = unparsed
    return frame


def read_ontario(folder: Path) -> dict[str, pd.DataFrame]:
    spec = rules("ontario_mto")
    collected: dict[str, list[pd.DataFrame]] = {}
    for path in sorted(folder.glob("*.zip")):
        year = int(path.name[:4])
        found = {}
        for member, content in _members(path).items():
            basename = PurePosixPath(member.split("!")[-1]).name
            match = REPORT_MEMBER.match(basename)
            if not match or basename.lower().endswith(" - fr.txt"):
                continue
            report = spec["report_aliases"].get(match["report"].upper(), match["report"].upper())
            if int(match["year"]) != year or report in found:
                raise TransportSilverError(f"{path.name}: unexpected or repeated report {member}")
            found[report] = member
            frame = _read_report(content, text_columns=set(spec["text_columns"][report]), year=year, member=member)
            missing = [c for c in spec["required_columns"][report] if c not in frame.columns]
            if missing:
                raise TransportSilverError(f"{path.name}: report {report} is missing {missing}")
            collected.setdefault(report, []).append(frame)
        if sorted(found) != sorted(spec["expected_reports"]):
            raise TransportSilverError(f"{path.name}: reports found {sorted(found)}")
    return {f"report_{report.lower()}": pd.concat(frames, ignore_index=True)
            for report, frames in sorted(collected.items())}
