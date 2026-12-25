"""Number formatting and sentence building, shared by the engine and the explanations."""

from __future__ import annotations

import re
from decimal import ROUND_HALF_UP, Decimal

from . import model
from .schema import PARAM_FIELDS, SKU_FIELDS

UNITS = {f.name: f.unit for f in (*PARAM_FIELDS, *SKU_FIELDS)}
UNITS.update({s["key"]: s["unit"] for s in (*model.SKU_STEPS, *model.PLAN_STEPS)})
UNITS.update({k: t["unit"] for k, t in model.TEXT_VALUES.items()})
UNITS.update(total_prebuild_units="units", infeasible_units="units")

_NAME = re.compile(r"[a-z_][a-z_0-9]*")


def fmt(value, decimals: int = 2) -> str:
    """1234.50 becomes '1,234.5'. Halves round up, the same as in the browser."""
    quantum = Decimal(1).scaleb(-decimals)
    number = Decimal(repr(value)).quantize(quantum, rounding=ROUND_HALF_UP)
    text = f"{number:,f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return "0" if text == "-0" else text


def fmt_text(name: str, value) -> str:
    """Numbers inside sentences: whole units, days to one decimal."""
    return fmt(value, 0 if UNITS.get(name, "").startswith("units") and abs(value) >= 10 else 1)


def fill(template: str, values: dict) -> str:
    return re.sub(r"\{(\w+)\}", lambda m: fmt_text(m[1], values[m[1]]), template)


def substitute(expr: str, values: dict) -> str:
    """Replace each name in an expression with its value."""
    def swap(match):
        name = match[0]
        if name not in values:      # max()
            return name
        text = fmt(values[name], 4 if UNITS.get(name) == "x" else 2)
        return f"({text})" if text.startswith("-") else text
    return _NAME.sub(swap, expr)


def rule_for(status: str) -> dict:
    return next(r for r in model.STATUS_RULES if r["status"] == status)
