"""
The data structure the analysis engine accepts.

Every field is described once, here. The Excel template, the CSV templates, the
JSON Schema, the browser form and the validation messages are all produced from
these definitions, so they cannot disagree with each other.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Optional


@dataclass(frozen=True)
class Field:
    name: str
    type: str                       # "int", "number", "text", "code", "choice" or "date"
    label: str
    description: str
    unit: str = ""
    required: bool = False
    default: Any = None
    minimum: Optional[float] = None
    maximum: Optional[float] = None
    above: Optional[float] = None   # value must be strictly greater than this
    choices: tuple = ()
    aliases: tuple = ()             # other column names accepted on import
    example: Any = None


PARAM_FIELDS = (
    Field("stop_days", "int", "Calendar stop days", "Calendar days with zero output",
          "days", default=14, minimum=1, maximum=365),
    Field("ramp_down_days", "int", "Ramp-down days",
          "Days before the stop at reduced output. Counted as zero output.",
          "days", default=3, minimum=0, maximum=90),
    Field("ramp_up_days", "int", "Ramp-up days",
          "Days after restart before full yield. Counted as zero output.",
          "days", default=3, minimum=0, maximum=90),
    Field("prebuild_weeks", "int", "Pre-build window",
          "Weeks available to build stock before ramp-down",
          "weeks", default=4, minimum=1, maximum=52),
    Field("prod_days_per_week", "int", "Production days per week",
          "Production days per week in the pre-build window",
          "days/week", default=5, minimum=1, maximum=7),
    Field("line_capacity_per_day", "int", "Spare line capacity per day",
          "Extra units per day on top of normal demand production",
          "units/day", default=10_000, minimum=0),
    Field("safety_stock_days", "int", "Safety stock cover",
          "Days of demand still in stock when full output returns",
          "days", default=7, minimum=0, maximum=365),
    Field("downstream_buffer_days", "int", "Downstream buffer",
          "Days from factory gate to consumer (DC and retail)",
          "days", default=14, minimum=0, maximum=365),
    Field("tight_margin_days", "int", "Tight margin threshold",
          "A shelf-life margin below this many days is flagged TIGHT",
          "days", default=14, minimum=0, maximum=365),
    Field("stop_start_date", "date", "Stop start date",
          "First day with zero output (YYYY-MM-DD). Optional, adds calendar dates to the plan.",
          "date"),
)

SKU_FIELDS = (
    Field("id", "code", "SKU code", "Unique SKU code. Letters and leading zeros are kept.",
          required=True, aliases=("sku", "sku_id", "sku_code", "item_code", "material"),
          example="SKU-001"),
    Field("name", "text", "Product name", "Product name", required=True,
          aliases=("sku_name", "product", "product_name", "description"),
          example="Breakfast cereal 500g"),
    Field("daily_demand", "number", "Average daily demand",
          "Average units sold per calendar day", "units/day", required=True, minimum=0,
          aliases=("avg_daily_demand", "average_daily_demand", "demand_per_day"), example=500),
    Field("current_stock", "number", "Current stock",
          "Units on hand now at the factory or DC", "units", required=True, minimum=0,
          aliases=("stock", "stock_on_hand", "on_hand", "inventory"), example=3500),
    Field("shelf_life_days", "int", "Shelf life",
          "Usable shelf life of goods made today", "days", required=True, minimum=1,
          aliases=("shelf_life", "shelflife", "shelflife_days"), example=180),
    Field("demand_multiplier", "number", "Demand multiplier",
          "Seasonal or promo uplift. 1.2 means 20% more demand.", "x", default=1.0, above=0,
          aliases=("multiplier", "uplift", "promo_multiplier"), example=1.0),
    Field("alt_supply", "number", "Alternative supply",
          "Units a co-packer or sister plant will deliver during the stop", "units",
          default=0.0, minimum=0,
          aliases=("alternative_supply", "copacker_supply", "co_packer_supply"), example=0),
    Field("abc_class", "choice", "ABC class", "A for high volume, C for low volume",
          default="B", choices=("A", "B", "C"), aliases=("abc", "class"), example="A"),
)

EXAMPLE_SKUS = (
    {"id": "SKU-001", "name": "Breakfast cereal 500g", "daily_demand": 500, "current_stock": 3500,
     "shelf_life_days": 180, "demand_multiplier": 1.0, "alt_supply": 0, "abc_class": "A"},
    {"id": "SKU-002", "name": "Chilled soup 400ml", "daily_demand": 200, "current_stock": 1200,
     "shelf_life_days": 60, "demand_multiplier": 1.2, "alt_supply": 0, "abc_class": "B"},
    {"id": "SKU-003", "name": "Specialty sauce 250ml", "daily_demand": 50, "current_stock": 1500,
     "shelf_life_days": 365, "demand_multiplier": 1.0, "alt_supply": 0, "abc_class": "C"},
)


@dataclass(frozen=True)
class Issue:
    """One problem found in the input. Errors block the row, warnings do not."""

    level: str          # "error" or "warning"
    where: str          # e.g. "SKU row 3" or "parameters"
    field: str
    message: str

    def to_dict(self) -> dict:
        return {"level": self.level, "where": self.where, "field": self.field,
                "message": self.message}

    def __str__(self) -> str:
        spot = f"{self.where}, {self.field}" if self.field else self.where
        return f"{self.level.upper()} {spot}: {self.message}"


def is_blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and value.strip() == "")


def normalise_name(name: Any) -> str:
    """Turn a header such as 'Shelf Life (days)' into 'shelf_life'."""
    text = str(name if name is not None else "").replace("\ufeff", "").split("(")[0]
    return "_".join(text.strip().lower().replace("-", " ").replace("_", " ").split())


def field_lookup(fields: tuple) -> dict:
    """Map every accepted spelling of a column to its field name."""
    lookup = {}
    for f in fields:
        for spelling in (f.name, f.label, *f.aliases):
            lookup[normalise_name(spelling)] = f.name
    return lookup


def parse_value(f: Field, raw: Any) -> Any:
    """Convert one raw cell to the field's type, or raise ValueError with a plain reason."""
    if isinstance(raw, bool):
        raise ValueError(f"'{raw}' is not valid here")

    if f.type == "text":
        return str(raw).strip()

    if f.type == "code":
        if isinstance(raw, float) and raw.is_integer():
            return int(raw)
        text = str(raw).strip()
        # Plain integers stay integers. "00123" keeps its zeros.
        return int(text) if text.isascii() and text.isdigit() and str(int(text)) == text else text

    if f.type == "choice":
        text = str(raw).strip().upper()
        if text not in f.choices:
            raise ValueError(f"'{raw}' must be one of {', '.join(f.choices)}")
        return text

    if f.type == "date":
        if isinstance(raw, datetime):
            return raw.date()
        if isinstance(raw, date):
            return raw
        try:
            return date.fromisoformat(str(raw).strip()[:10])
        except ValueError:
            raise ValueError(f"'{raw}' is not a date. Use YYYY-MM-DD.") from None

    try:
        number = float(raw)
    except (TypeError, ValueError):
        raise ValueError(f"'{raw}' is not a number. Use plain digits such as 1500 or 0.5, "
                         "with no thousands separator.") from None
    if number != number or number in (float("inf"), float("-inf")):
        raise ValueError(f"'{raw}' is not a usable number")
    if f.type == "int":
        if not number.is_integer():
            raise ValueError(f"{raw} must be a whole number")
        number = int(number)
    if f.minimum is not None and number < f.minimum:
        raise ValueError(f"{raw} is below the minimum of {f.minimum}")
    if f.above is not None and number <= f.above:
        raise ValueError(f"{raw} must be greater than {f.above}")
    if f.maximum is not None and number > f.maximum:
        raise ValueError(f"{raw} is above the maximum of {f.maximum}")
    return number


def parse_record(record: dict, fields: tuple, where: str) -> tuple:
    """
    Validate one record. Returns (values, issues).

    Blank optional fields fall back to their default. Every problem is reported,
    not just the first one.
    """
    lookup = field_lookup(fields)
    issues, given = [], {}
    for key, raw in record.items():
        name = lookup.get(normalise_name(key))
        if name is None:
            continue            # unknown columns are reported once by the caller
        if name in given and not is_blank(given[name]):
            if not is_blank(raw):
                issues.append(Issue("warning", where, name, f"'{key}' repeats this field and was ignored"))
            continue
        given[name] = raw

    values = {}
    for f in fields:
        raw = given.get(f.name)
        if is_blank(raw):
            if f.required:
                issues.append(Issue("error", where, f.name, "is required but is missing or blank"))
            values[f.name] = f.default
            continue
        try:
            values[f.name] = parse_value(f, raw)
        except ValueError as exc:
            issues.append(Issue("error", where, f.name, str(exc)))
            values[f.name] = f.default
    return values, issues


def unknown_names(names, fields: tuple, ignore: tuple = ()) -> list:
    lookup = field_lookup(fields)
    skip = {normalise_name(n) for n in ignore}
    return [str(n) for n in names
            if normalise_name(n) and normalise_name(n) not in lookup and normalise_name(n) not in skip]


def json_schema() -> dict:
    """JSON Schema for the {"params": ..., "skus": [...]} payload."""
    def prop(f: Field) -> dict:
        kinds = {"int": {"type": "integer"}, "number": {"type": "number"},
                 "text": {"type": "string", "minLength": 1},
                 "code": {"type": ["string", "integer"]},
                 "choice": {"type": "string", "enum": list(f.choices)},
                 "date": {"type": "string", "format": "date"}}
        out = dict(kinds[f.type], title=f.label,
                   description=f.description + (f" Unit: {f.unit}." if f.unit not in ("", "date") else ""))
        if f.minimum is not None:
            out["minimum"] = f.minimum
        if f.maximum is not None:
            out["maximum"] = f.maximum
        if f.above is not None:
            out["exclusiveMinimum"] = f.above
        if f.default is not None:
            out["default"] = f.default
        return out

    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": "Planned stop analysis input",
        "type": "object",
        "required": ["skus"],
        "properties": {
            "params": {"type": "object", "properties": {f.name: prop(f) for f in PARAM_FIELDS}},
            "skus": {"type": "array", "minItems": 1, "items": {
                "type": "object",
                "required": [f.name for f in SKU_FIELDS if f.required],
                "properties": {f.name: prop(f) for f in SKU_FIELDS}}},
        },
    }
