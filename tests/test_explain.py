"""The explanation must be true: every claim in it is checked against the engine."""

import random
from dataclasses import replace
from datetime import date

import pytest

from calculator import SkuInput, StopParams, calculate_all, calculate_sku, explain_plan, explain_sku
from planned_stop.explain import render_markdown, render_text
from tests.test_browser_engine import random_case


def sku(**changes) -> SkuInput:
    base = dict(id="S1", name="Soup", daily_demand=200, current_stock=1200, shelf_life_days=60, demand_multiplier=1.2)
    return SkuInput(**{**base, **changes})


def lever(e: dict, key: str):
    return next((x["value"] for x in e["levers"] if x["key"] == key), None)


@pytest.fixture(scope="module")
def cases():
    rng = random.Random(7)
    return [(s, p) for skus, p in (random_case(rng) for _ in range(400)) for s in skus]


def test_worked_example_by_hand():
    e = explain_sku(sku(), StopParams())
    values = {s["key"]: s["value"] for s in e["steps"]}
    assert values["effective_stop_days"] == 20           # 3 + 14 + 3
    assert values["adjusted_daily_demand"] == 240        # 200 x 1.2
    assert values["prebuild_needed"] == 5280             # 240 x 20 + 240 x 7 - 1200
    assert values["shelf_margin"] == -2                  # 60 - (28 + 20 + 14)
    assert e["status"] == "INFEASIBLE"
    step = next(s for s in e["steps"] if s["key"] == "prebuild_needed")
    assert step["substitution"] == "max(0, 6,480 - 1,200)"


def test_explanation_and_result_agree(cases):
    for s, p in cases:
        e, r = explain_sku(s, p), calculate_sku(s, p)
        values = {x["key"]: x["value"] for x in e["steps"]}
        assert (e["status"], e["action"]) == (r.status, r.action)
        assert r.prebuild_needed == round(values["prebuild_needed"], 2)
        assert [w["code"] for w in e["warnings"]] == r.warnings


def test_drivers_add_up_to_the_prebuild(cases):
    for s, p in cases:
        e = explain_sku(s, p)
        needed = next(x["value"] for x in e["steps"] if x["key"] == "prebuild_needed")
        assert max(0, sum(d["units"] for d in e["drivers"])) == pytest.approx(needed, abs=1e-4)


def test_exactly_one_rule_decides(cases):
    for s, p in cases:
        e = explain_sku(s, p)
        assert [d["status"] for d in e["decision"] if d["outcome"] == "yes"] == [e["status"]]


def test_levers_do_what_they_say(cases):
    used = set()
    for s, p in cases:
        e = explain_sku(s, p)
        used |= {x["key"] for x in e["levers"]}
        # prebuild_weeks accepts a fraction here so that a lead time in days can be tested exactly
        for key, expected in (("start_later", {"TIGHT", "OK"}), ("start_later_for_ok", {"OK"})):
            days = lever(e, key)
            if days is not None:
                assert calculate_sku(s, replace(p, prebuild_weeks=days / 7)).status in expected
                assert calculate_sku(s, replace(p, prebuild_weeks=(days + 1) / 7)).status not in expected
        if lever(e, "no_safe_start") is not None:
            assert calculate_sku(s, replace(p, prebuild_weeks=1 / 7)).status == "INFEASIBLE"
        life = lever(e, "longer_shelf_life")
        if life is not None:
            assert calculate_sku(replace(s, shelf_life_days=life), p).status == "OK"
            if p.tight_margin_days:
                assert calculate_sku(replace(s, shelf_life_days=life - 1), p).status != "OK"
        units = lever(e, "more_supply")
        if units is not None:
            assert calculate_sku(replace(s, alt_supply=s.alt_supply + units), p).status == "COVERED"
        extra = lever(e, "overrun_room")
        if extra is not None:
            assert calculate_sku(s, replace(p, stop_days=p.stop_days + extra)).status != "INFEASIBLE"
            assert calculate_sku(s, replace(p, stop_days=p.stop_days + extra + 1)).status == "INFEASIBLE"
        spare = lever(e, "spare_units")
        if spare is not None and spare <= s.current_stock:
            assert calculate_sku(replace(s, current_stock=s.current_stock - spare), p).status == "COVERED"
    assert used == {"start_later", "start_later_for_ok", "no_safe_start", "longer_shelf_life",
                    "more_supply", "overrun_room", "spare_units"}


def test_what_if_never_goes_below_the_allowed_minimum():
    keys = {w["key"] for w in explain_sku(sku(), StopParams(prebuild_weeks=1, safety_stock_days=0))["what_if"]}
    assert keys == {"stop_plus_1", "stop_plus_7", "demand_plus_10"}


def test_covered_on_units_but_not_on_shelf_life_is_flagged():
    r = calculate_sku(sku(current_stock=99_999, shelf_life_days=10), StopParams())
    assert r.status == "COVERED"
    assert "COVERED_BUT_SHORT_LIFE" in r.warnings


def test_zero_capacity_is_not_reported_as_fine():
    result = calculate_all([sku()], StopParams(line_capacity_per_day=0))
    assert result.capacity_ok is False
    assert "NO_CAPACITY" in result.warnings


def test_capacity_shortfall_names_the_rate_that_would_fit():
    params = StopParams(line_capacity_per_day=100)
    result = calculate_all([sku()], params)
    assert result.capacity_ok is False and "CAPACITY_SHORT" in result.warnings
    rate = next(s["value"] for s in explain_plan([sku()], params)["steps"] if s["key"] == "capacity_needed_per_day")
    assert calculate_all([sku()], replace(params, line_capacity_per_day=rate)).capacity_ok is True


def test_calendar_and_earliest_production_date():
    params = StopParams(stop_start_date=date(2027, 3, 4))
    plan = explain_plan([sku(), sku(id="S2", shelf_life_days=365)], params)
    assert plan["calendar"] == {"prebuild_start": "2027-02-01", "ramp_down_start": "2027-03-01",
                                "stop_start": "2027-03-04", "restart": "2027-03-18", "full_output": "2027-03-21"}
    assert plan["skus"][0]["earliest_production_date"] == "2027-02-03"   # 26 days before ramp-down
    assert plan["skus"][1]["earliest_production_date"] == "2027-02-01"   # never before the window opens


def test_tight_threshold_can_be_changed():
    s = sku(shelf_life_days=70)
    assert calculate_sku(s, StopParams()).status == "TIGHT"
    assert calculate_sku(s, StopParams(tight_margin_days=5)).status == "OK"


def test_reports_render_for_every_status():
    skus = [sku(), sku(id=2, name="A | B", shelf_life_days=65), sku(id=3, shelf_life_days=400), sku(id=4, current_stock=99_999)]
    plan = explain_plan(skus, StopParams())
    report = render_markdown(plan)
    for e in plan["skus"]:
        assert e["headline"] in report and e["headline"] in render_text(e)
    assert "A \\| B" in report
