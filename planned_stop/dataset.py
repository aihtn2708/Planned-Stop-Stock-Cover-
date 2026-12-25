"""
Loads and validates the analysis input.

Accepted sources, all with the same fields (see schema.py):
    an .xlsx file made from the template (sheets "Parameters" and "SKUs")
    a folder holding skus.csv and, optionally, parameters.csv
    a single SKU .csv file
    a .json file shaped {"params": {...}, "skus": [...]}
"""

from __future__ import annotations

import csv
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import List

from .engine import SkuInput, StopParams
from .schema import (PARAM_FIELDS, SKU_FIELDS, Issue, field_lookup, is_blank, normalise_name,
                     parse_record, unknown_names)

# Helper columns in the Excel template that the engine does not read.
HELPER_COLUMNS = ("row_check",)


class DatasetError(ValueError):
    """The file cannot be read as an analysis input at all."""


@dataclass
class Dataset:
    params: StopParams = field(default_factory=StopParams)
    skus: List[SkuInput] = field(default_factory=list)
    issues: List[Issue] = field(default_factory=list)

    @property
    def errors(self) -> List[Issue]:
        return [i for i in self.issues if i.level == "error"]


def from_records(params: dict, sku_rows: list) -> Dataset:
    """
    Validate raw records. sku_rows is a list of (location, record) pairs.

    A SKU row with an error is left out of `skus` and listed in `issues`, so the
    caller decides whether to stop or go on without it.
    """
    values, issues = parse_record(params, PARAM_FIELDS, "parameters")
    for name in unknown_names(params, PARAM_FIELDS):
        issues.append(Issue("warning", "parameters", name, "is not a known parameter and was ignored"))

    columns = dict.fromkeys(name for _, row in sku_rows for name in row)
    for name in unknown_names(columns, SKU_FIELDS, HELPER_COLUMNS):
        issues.append(Issue("warning", "SKU data", name, "is not a known column and was ignored"))

    skus, seen = [], {}
    for where, row in sku_rows:
        sku, row_issues = parse_record(row, SKU_FIELDS, where)
        issues += row_issues
        if any(i.level == "error" for i in row_issues):
            continue
        key = str(sku["id"])
        if key in seen:
            issues.append(Issue("warning", where, "id", f"{key} is already used in {seen[key]}. Both are counted."))
        seen.setdefault(key, where)
        skus.append(SkuInput(**sku))
    return Dataset(StopParams(**values), skus, issues)


def from_payload(body: dict) -> Dataset:
    """Validate a JSON payload, as used by the API and .json files."""
    if not isinstance(body, dict):
        raise DatasetError("Input must be a JSON object with 'params' and 'skus'")
    params, skus = body.get("params") or {}, body.get("skus")
    if not isinstance(params, dict):
        raise DatasetError("'params' must be an object")
    if not isinstance(skus, list) or not skus:
        raise DatasetError("'skus' must be a non-empty list")
    if not all(isinstance(s, dict) for s in skus):
        raise DatasetError("every item in 'skus' must be an object")
    return from_records(params, [(f"SKU at index {i}", s) for i, s in enumerate(skus)])


# ── Tables ───────────────────────────────────────────────────────────────────

def _sku_rows(table: list, first_row: int = 1) -> list:
    """Turn a table whose first row is the header into (location, record) pairs."""
    if not table:
        raise DatasetError("The SKU table is empty")
    header = ["" if h is None else str(h) for h in table[0]]
    lookup = field_lookup(SKU_FIELDS)
    known = {i for i, h in enumerate(header) if normalise_name(h) in lookup}
    if not known:
        raise DatasetError("No known column names in the header row. Expected: "
                           + ", ".join(f.name for f in SKU_FIELDS))
    rows = []
    for offset, cells in enumerate(table[1:], first_row + 1):
        # A row that is empty in every known column is only spacing.
        if all(is_blank(c) for i, c in enumerate(cells) if i in known):
            continue
        rows.append((f"SKU row {offset}", {h: c for h, c in zip(header, cells) if h.strip()}))
    return rows


def _param_values(table: list) -> dict:
    """Read a two-column name and value table. The header row is optional."""
    out = {}
    for row in table:
        if len(row) >= 2 and not is_blank(row[0]) and normalise_name(row[0]) != "parameter":
            out[str(row[0])] = row[1]
    return out


def _read_csv(path: Path) -> list:
    # utf-8-sig also accepts files saved from Excel, which start with a byte order mark.
    try:
        text = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        raise DatasetError(f"{path.name} is not UTF-8. In Excel, save it as 'CSV UTF-8'.") from None
    first = text.split("\n", 1)[0]
    delimiter = ";" if first.count(";") > first.count(",") else ","
    return list(csv.reader(text.splitlines(keepends=True), delimiter=delimiter))


def _read_xlsx(path: Path) -> Dataset:
    try:
        from openpyxl import load_workbook
    except ImportError:
        raise DatasetError("Reading Excel files needs openpyxl: pip install openpyxl") from None
    try:
        book = load_workbook(path, data_only=True, read_only=True)
    except Exception as exc:
        raise DatasetError(f"{path.name} could not be opened as an Excel file: {exc}") from None
    try:
        sheets = {s.title.strip().lower(): [list(r) for r in s.iter_rows(values_only=True)]
                  for s in book.worksheets}
    finally:
        book.close()
    if "skus" not in sheets:
        raise DatasetError(f"{path.name} has no sheet called 'SKUs'")
    return from_records(_param_values(sheets.get("parameters", [])), _sku_rows(sheets["skus"]))


def load_dataset(source) -> Dataset:
    """Load any supported source. Raises DatasetError when it cannot be read."""
    path = Path(source)
    if not path.exists():
        raise DatasetError(f"file not found: {path}")
    if path.is_dir():
        if not (path / "skus.csv").exists():
            raise DatasetError(f"{path} has no skus.csv")
        params = path / "parameters.csv"
        return from_records(_param_values(_read_csv(params)) if params.exists() else {},
                            _sku_rows(_read_csv(path / "skus.csv")))
    suffix = path.suffix.lower()
    if suffix == ".csv":
        return from_records({}, _sku_rows(_read_csv(path)))
    if suffix == ".xlsx":
        return _read_xlsx(path)
    if suffix == ".json":
        try:
            return from_payload(json.loads(path.read_text(encoding="utf-8-sig")))
        except json.JSONDecodeError as exc:
            raise DatasetError(f"{path.name} is not valid JSON: {exc}") from None
    raise DatasetError(f"{path.name}: use .xlsx, .csv, .json or a folder with skus.csv")
