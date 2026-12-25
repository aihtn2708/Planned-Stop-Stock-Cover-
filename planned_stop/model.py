"""
The calculation model, written as data.

Each step holds the expression that is actually evaluated. The explanation shows
that same expression, so what a planner reads is what the engine ran. The browser
runs the same definitions through static/model.js, which is generated from this
file by `python -m planned_stop.build`.

Expressions use only names, numbers, + - * / and max(), plus < <= > >= == in
conditions. That subset means the same thing in Python and in JavaScript.
"""

MODEL_VERSION = "2.0"

# One SKU, evaluated top to bottom. Later steps can use earlier ones.
SKU_STEPS = [
    {"key": "effective_stop_days", "label": "Effective stop days", "unit": "days",
     "expr": "ramp_down_days + stop_days + ramp_up_days",
     "why": "Ramp-down and ramp-up count as lost output, so demand must be covered for the whole span."},
    {"key": "adjusted_daily_demand", "label": "Adjusted daily demand", "unit": "units/day",
     "expr": "daily_demand * demand_multiplier",
     "why": "Applies the seasonal or promo uplift."},
    {"key": "demand_to_cover", "label": "Demand to cover", "unit": "units",
     "expr": "adjusted_daily_demand * effective_stop_days",
     "why": "Units customers will take while the line is not at full output."},
    {"key": "safety_stock_units", "label": "Safety stock", "unit": "units",
     "expr": "adjusted_daily_demand * safety_stock_days",
     "why": "Stock that should still be there when full output returns."},
    {"key": "gross_requirement", "label": "Total units needed", "unit": "units",
     "expr": "demand_to_cover + safety_stock_units",
     "why": "Everything the stop asks for, before using what you already have."},
    {"key": "supply_available", "label": "Units already available", "unit": "units",
     "expr": "current_stock + alt_supply",
     "why": "Stock on hand plus deliveries from a co-packer or sister plant."},
    {"key": "prebuild_needed", "label": "Pre-build needed", "unit": "units",
     "expr": "max(0, gross_requirement - supply_available)",
     "why": "The gap to build before ramp-down. It never goes below zero."},
    {"key": "shelf_life_required", "label": "Shelf life required", "unit": "days",
     "expr": "prebuild_weeks * 7 + effective_stop_days + downstream_buffer_days",
     "why": "The first unit built waits out the whole window, then the stop, then transit."},
    {"key": "shelf_margin", "label": "Shelf-life margin", "unit": "days",
     "expr": "shelf_life_days - shelf_life_required",
     "why": "Days to spare for that first unit. Below zero means it expires."},
    {"key": "max_lead_days", "label": "Longest safe lead time", "unit": "days",
     "expr": "shelf_life_days - effective_stop_days - downstream_buffer_days",
     "why": "How many days before ramp-down production can start without goods expiring."},
]

# Checked in order. The first rule that is true decides the status.
STATUS_RULES = [
    {"status": "COVERED", "when": "prebuild_needed == 0",
     "meaning": "Nothing to build",
     "headline": "No pre-build needed. The {supply_available} units available meet the "
                 "{gross_requirement} units needed.",
     "action": "No pre-build needed. Monitor stock levels weekly during the run-up."},
    {"status": "INFEASIBLE", "when": "shelf_margin < 0",
     "meaning": "The first units built would expire",
     "headline": "{prebuild_needed} units are missing, but shelf life is {shelf_margin_short} days "
                 "too short to build them across the full window.",
     "action": "Shelf life too short by {shelf_margin_short}d. Options: (1) source from co-packer, "
               "(2) shorten pre-build window / start closer to the stop, (3) accept planned stockout "
               "with commercial sign-off, (4) explore shelf-life extension."},
    {"status": "TIGHT", "when": "shelf_margin < tight_margin_days",
     "meaning": "Shelf life holds with little to spare",
     "headline": "Pre-build {prebuild_needed} units. Shelf life holds with only {shelf_margin} "
                 "days to spare.",
     "action": "Pre-build {prebuild_needed} units. Shelf margin is only +{shelf_margin}d, so delay "
               "the production start or enforce strict FIFO. Review downstream buffer assumption."},
    {"status": "OK", "when": None,
     "meaning": "Build it, shelf life is comfortable",
     "headline": "Pre-build {prebuild_needed} units. Shelf life leaves {shelf_margin} days to spare.",
     "action": "Pre-build {prebuild_needed} units spread across the {prebuild_weeks}-week pre-build "
               "window. Enforce FIFO rotation."},
]

# What would change the answer. Shown when the status matches and every condition is true.
LEVERS = [
    {"key": "start_later", "statuses": ["INFEASIBLE"], "when": ["max_lead_days >= 1"],
     "expr": "max_lead_days", "unit": "days",
     "text": "Start production no more than {value} days before ramp-down and shelf life holds."},
    {"key": "no_safe_start", "statuses": ["INFEASIBLE"], "when": ["max_lead_days < 1"],
     "expr": "max_lead_days", "unit": "days",
     "text": "No start date works. Even goods made on the last day before ramp-down would run out of "
             "shelf life, so plan on alternative supply or an agreed stockout."},
    {"key": "start_later_for_ok", "statuses": ["TIGHT"], "when": ["max_lead_days - tight_margin_days >= 1"],
     "expr": "max_lead_days - tight_margin_days", "unit": "days",
     "text": "Start production no more than {value} days before ramp-down to move this SKU to OK."},
    {"key": "longer_shelf_life", "statuses": ["INFEASIBLE", "TIGHT"], "when": [],
     "expr": "shelf_life_required + tight_margin_days", "unit": "days",
     "text": "A shelf life of {value} days or more would move this SKU to OK."},
    {"key": "more_supply", "statuses": ["OK", "TIGHT", "INFEASIBLE"], "when": [],
     "expr": "prebuild_needed", "unit": "units",
     "text": "An extra {value} units from a co-packer or sister plant would remove the pre-build."},
    {"key": "overrun_room", "statuses": ["OK", "TIGHT"], "when": ["shelf_margin >= 1"],
     "expr": "shelf_margin", "unit": "days",
     "text": "If the stop overruns, shelf life still holds for up to {value} extra days."},
    {"key": "spare_units", "statuses": ["COVERED"], "when": [],
     "expr": "supply_available - gross_requirement", "unit": "units",
     "text": "There are {value} units to spare before a pre-build is needed."},
]

# Re-runs of the same SKU with one input changed.
WHAT_IF = [
    {"key": "stop_plus_1", "label": "Stop runs 1 day longer", "field": "stop_days", "op": "add", "amount": 1},
    {"key": "stop_plus_7", "label": "Stop runs 7 days longer", "field": "stop_days", "op": "add", "amount": 7},
    {"key": "demand_plus_10", "label": "Demand is 10% higher", "field": "demand_multiplier", "op": "mul", "amount": 1.1},
    {"key": "safety_minus_1", "label": "Safety stock cut by 1 day", "field": "safety_stock_days", "op": "add", "amount": -1},
    {"key": "window_minus_1", "label": "Pre-build window 1 week shorter", "field": "prebuild_weeks", "op": "add", "amount": -1},
]

SKU_WARNINGS = [
    {"code": "NO_DEMAND", "when": ["adjusted_daily_demand == 0"],
     "text": "Daily demand is zero, so this SKU always shows as covered. Check the demand figure."},
    {"code": "COVERED_BUT_SHORT_LIFE",
     "when": ["prebuild_needed == 0", "max_lead_days < 0", "adjusted_daily_demand > 0"],
     "text": "The unit count covers the stop, but shelf life ({shelf_life_days} days) is shorter than the "
             "stop plus transit ({stop_and_transit_days} days). Some of this stock will expire before "
             "production is back."},
    {"code": "STOCK_MAY_EXPIRE",
     "when": ["adjusted_daily_demand > 0",
              "current_stock > max(0, adjusted_daily_demand * (shelf_life_days - downstream_buffer_days))"],
     "text": "Stock on hand is more than can be sold within its shelf life, so part of it may expire. "
             "The engine still counts all of it."},
]

# Names used only inside the texts above.
TEXT_VALUES = {
    "shelf_margin_short": {"expr": "0 - shelf_margin", "unit": "days"},
    "stop_and_transit_days": {"expr": "effective_stop_days + downstream_buffer_days", "unit": "days"},
}

# All SKUs together. total_prebuild_units and infeasible_units are summed from the SKU results.
# When the zero_if value is zero the step returns 0 instead of dividing by it.
PLAN_STEPS = [
    {"key": "production_days_available", "label": "Production days available", "unit": "days",
     "expr": "prebuild_weeks * prod_days_per_week",
     "why": "Working days inside the pre-build window."},
    {"key": "window_capacity_units", "label": "Capacity in the window", "unit": "units",
     "expr": "production_days_available * line_capacity_per_day",
     "why": "The most the line can add on top of normal production."},
    {"key": "production_days_required", "label": "Production days required", "unit": "days",
     "expr": "total_prebuild_units / line_capacity_per_day", "zero_if": "line_capacity_per_day",
     "why": "Days of spare capacity the full pre-build uses."},
    {"key": "capacity_utilisation_pct", "label": "Capacity used", "unit": "%",
     "expr": "production_days_required / production_days_available * 100", "zero_if": "production_days_available",
     "why": "Above 100% the plan does not fit."},
    {"key": "capacity_gap_units", "label": "Capacity gap", "unit": "units",
     "expr": "max(0, total_prebuild_units - window_capacity_units)",
     "why": "Units that cannot be built inside the window."},
    {"key": "capacity_needed_per_day", "label": "Capacity needed per day", "unit": "units/day",
     "expr": "total_prebuild_units / production_days_available", "zero_if": "production_days_available",
     "why": "Spare output per day that would make the plan fit exactly."},
]

PLAN_WARNINGS = [
    {"code": "NO_CAPACITY", "when": ["line_capacity_per_day == 0", "total_prebuild_units > 0"],
     "text": "Spare line capacity is zero, so none of the {total_prebuild_units} units can be built."},
    {"code": "CAPACITY_SHORT", "when": ["line_capacity_per_day > 0", "capacity_gap_units > 0"],
     "text": "The line is {capacity_gap_units} units short over the window. It would need "
             "{capacity_needed_per_day} units a day."},
    {"code": "INFEASIBLE_IN_TOTAL", "when": ["infeasible_units > 0"],
     "text": "{infeasible_units} units of the total belong to SKUs that cannot be built across the full "
             "window because of shelf life."},
]

ASSUMPTIONS = [
    "Normal production keeps up with normal demand until ramp-down starts, so today's stock is still there when the stop begins.",
    "Ramp-down and ramp-up days count as zero output. This is cautious, because real lines make something on those days.",
    "Demand is flat at the adjusted daily rate. Weekday and pay-day peaks are not modelled.",
    "Shelf life is tested on the first unit built, on day one of the window. Units built later have more margin.",
    "All pre-build shares one pool of spare capacity. Changeovers and line restrictions per SKU are not modelled.",
    "Alternative supply arrives in time and in full.",
]
