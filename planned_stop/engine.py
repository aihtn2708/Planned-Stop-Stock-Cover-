"""
The calculation engine. It evaluates the steps in model.py, in order, and keeps
every intermediate value so that explain.py can show how a number came about.

Pure Python with no external dependencies.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, replace
from datetime import date, timedelta
from functools import lru_cache
from typing import List, Literal, Optional, Union

from . import model
from .text import fill, rule_for


# ── Data models ──────────────────────────────────────────────────────────────

@dataclass
class StopParams:
    """The planned stop and the planning constraints around it. See schema.PARAM_FIELDS."""

    stop_days: int = 14
    ramp_down_days: int = 3
    ramp_up_days: int = 3
    prebuild_weeks: int = 4
    prod_days_per_week: int = 5
    line_capacity_per_day: int = 10_000
    safety_stock_days: int = 7
    downstream_buffer_days: int = 14
    tight_margin_days: int = 14
    stop_start_date: Optional[date] = None

    @property
    def effective_stop_days(self) -> float:
        """Total days of lost or reduced output including ramp-down and ramp-up."""
        return self.ramp_down_days + self.stop_days + self.ramp_up_days

    @property
    def available_production_days(self) -> float:
        """Production days available in the pre-build window."""
        return self.prebuild_weeks * self.prod_days_per_week

    @property
    def shelf_life_required_base(self) -> float:
        """Minimum shelf life in days for goods made at the start of the pre-build window."""
        return self.prebuild_weeks * 7 + self.effective_stop_days + self.downstream_buffer_days


StatusType = Literal["OK", "COVERED", "TIGHT", "INFEASIBLE"]


@dataclass
class SkuInput:
    """Input data for one SKU. See schema.SKU_FIELDS."""

    id: Union[int, str]
    name: str
    daily_demand: float
    current_stock: float
    shelf_life_days: int
    demand_multiplier: float = 1.0
    alt_supply: float = 0.0
    abc_class: str = "B"


@dataclass
class SkuResult:
    """Calculated output for one SKU."""

    sku_id: Union[int, str]
    sku_name: str
    abc_class: str
    effective_days: float
    adjusted_daily_demand: float
    demand_to_cover: float
    safety_stock_units: float
    prebuild_needed: float
    shelf_life_required: float
    shelf_life_available: int
    shelf_margin: float
    shelf_life_ok: bool
    status: StatusType
    action: str
    warnings: List[str] = field(default_factory=list)
    """Codes from model.SKU_WARNINGS that apply to this SKU."""


@dataclass
class SummaryResult:
    """Totals across all SKUs for one set of stop parameters."""

    effective_stop_days: float
    total_prebuild_units: float
    production_days_required: float
    production_days_available: float
    capacity_utilisation_pct: float
    skus_at_risk: int
    skus_infeasible: int
    skus_total: int
    sku_results: List[SkuResult] = field(default_factory=list)
    capacity_ok: bool = True
    warnings: List[str] = field(default_factory=list)
    """Codes from model.PLAN_WARNINGS that apply to the plan."""

    def to_dict(self) -> dict:
        return asdict(self)


# ── Evaluating the model ─────────────────────────────────────────────────────

@lru_cache(maxsize=None)
def _compiled(expr: str):
    return compile(expr, "<model>", "eval")


def evaluate(expr: str, values: dict):
    """
    Evaluate one expression from model.py.

    Expressions come only from that file. User data is passed in as values and is
    never evaluated as code.
    """
    result = eval(_compiled(expr), {"__builtins__": {}, "max": max}, values)
    # Rounding removes float noise, so a gap of 0.0000000001 units is treated as zero.
    return result if isinstance(result, (bool, int)) else round(result, 6)


def holds(conditions: list, values: dict) -> bool:
    return all(evaluate(c, values) for c in conditions)


def run_steps(steps: list, values: dict) -> dict:
    for step in steps:
        zero_if = step.get("zero_if")
        values[step["key"]] = 0 if zero_if and values[zero_if] == 0 else evaluate(step["expr"], values)
    return values


def evaluate_sku(sku: SkuInput, params: StopParams) -> dict:
    """Every input and every intermediate value for one SKU, plus its status."""
    values = {**vars(params), **vars(sku)}
    run_steps(model.SKU_STEPS, values)
    for name, text_value in model.TEXT_VALUES.items():
        values[name] = evaluate(text_value["expr"], values)
    values["status"] = next(r["status"] for r in model.STATUS_RULES
                            if r["when"] is None or evaluate(r["when"], values))
    return values


def evaluate_plan(sku_values: list, params: StopParams) -> dict:
    """Every intermediate value for the plan as a whole."""
    values = dict(vars(params))
    values["total_prebuild_units"] = round(sum(v["prebuild_needed"] for v in sku_values), 6)
    values["infeasible_units"] = round(
        sum(v["prebuild_needed"] for v in sku_values if v["status"] == "INFEASIBLE"), 6)
    return run_steps(model.PLAN_STEPS, values)


def milestones(params: StopParams) -> dict:
    """Calendar dates for the plan. Empty when no stop start date is given."""
    if params.stop_start_date is None:
        return {}
    ramp_down = params.stop_start_date - timedelta(days=params.ramp_down_days)
    restart = params.stop_start_date + timedelta(days=params.stop_days)
    return {
        "prebuild_start": ramp_down - timedelta(weeks=params.prebuild_weeks),
        "ramp_down_start": ramp_down,
        "stop_start": params.stop_start_date,
        "restart": restart,
        "full_output": restart + timedelta(days=params.ramp_up_days),
    }


# ── Public API ───────────────────────────────────────────────────────────────

def _sku_result(sku: SkuInput, v: dict) -> SkuResult:
    return SkuResult(
        sku_id=sku.id,
        sku_name=sku.name,
        abc_class=sku.abc_class,
        effective_days=v["effective_stop_days"],
        adjusted_daily_demand=v["adjusted_daily_demand"],
        demand_to_cover=round(v["demand_to_cover"], 2),
        safety_stock_units=round(v["safety_stock_units"], 2),
        prebuild_needed=round(v["prebuild_needed"], 2),
        shelf_life_required=round(v["shelf_life_required"], 1),
        shelf_life_available=sku.shelf_life_days,
        shelf_margin=round(v["shelf_margin"], 1),
        shelf_life_ok=v["shelf_margin"] >= 0,
        status=v["status"],
        action=fill(rule_for(v["status"])["action"], v),
        warnings=[w["code"] for w in model.SKU_WARNINGS if holds(w["when"], v)],
    )


def calculate_sku(sku: SkuInput, params: StopParams) -> SkuResult:
    """Calculate the pre-build requirement and feasibility for one SKU."""
    return _sku_result(sku, evaluate_sku(sku, params))


def calculate_all(skus: List[SkuInput], params: StopParams) -> SummaryResult:
    """
    Calculate every SKU and return the totals.

    Example::

        from calculator import StopParams, SkuInput, calculate_all

        params = StopParams(stop_days=14, prebuild_weeks=4)
        skus = [SkuInput(id=1, name="Product A", daily_demand=500,
                         current_stock=3500, shelf_life_days=180)]
        print(calculate_all(skus, params).total_prebuild_units)
    """
    sku_values = [evaluate_sku(s, params) for s in skus]
    results = [_sku_result(s, v) for s, v in zip(skus, sku_values)]
    plan = evaluate_plan(sku_values, params)

    return SummaryResult(
        effective_stop_days=params.effective_stop_days,
        total_prebuild_units=round(plan["total_prebuild_units"], 2),
        production_days_required=round(plan["production_days_required"], 2),
        production_days_available=plan["production_days_available"],
        capacity_utilisation_pct=round(plan["capacity_utilisation_pct"], 1),
        skus_at_risk=sum(r.status in ("INFEASIBLE", "TIGHT") for r in results),
        skus_infeasible=sum(r.status == "INFEASIBLE" for r in results),
        skus_total=len(skus),
        sku_results=results,
        capacity_ok=plan["capacity_gap_units"] == 0,
        warnings=[w["code"] for w in model.PLAN_WARNINGS if holds(w["when"], plan)],
    )


def with_change(sku: SkuInput, params: StopParams, name: str, value) -> tuple:
    """The same case with one input changed, whichever side the input belongs to."""
    if hasattr(sku, name):
        return replace(sku, **{name: value}), params
    return sku, replace(params, **{name: value})
