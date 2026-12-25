"""
The public entry point, kept so existing imports go on working.

The engine itself is in the planned_stop package: model.py holds the formulas,
engine.py evaluates them and explain.py shows the working.
"""

from planned_stop.engine import (  # noqa: F401
    SkuInput,
    SkuResult,
    StatusType,
    StopParams,
    SummaryResult,
    calculate_all,
    calculate_sku,
)
from planned_stop.explain import explain_plan, explain_sku  # noqa: F401
