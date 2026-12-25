"""
Turns engine values into an explanation a planner can check by hand.

explain_sku() answers five questions: what is the result, how was it worked out,
why that status, what would change it, and what should be double-checked.
"""

from __future__ import annotations

from datetime import timedelta
from typing import List

from . import model
from .engine import (SkuInput, StopParams, evaluate, evaluate_plan, evaluate_sku, holds,
                     milestones, with_change)
from .schema import PARAM_FIELDS, SKU_FIELDS
from .text import fill, fmt, rule_for, substitute

# ── Building the explanation ─────────────────────────────────────────────────

def _steps(steps: list, values: dict) -> list:
    out = []
    for s in steps:
        skipped = s.get("zero_if") and values[s["zero_if"]] == 0
        out.append({"key": s["key"], "label": s["label"], "formula": s["expr"],
                    "substitution": f"{s['zero_if']} is 0" if skipped else substitute(s["expr"], values),
                    "value": values[s["key"]], "unit": s["unit"], "why": s["why"]})
    return out


def _warnings(rules: list, values: dict) -> list:
    return [{"code": w["code"], "message": fill(w["text"], values)}
            for w in rules if holds(w["when"], values)]


def _decision(values: dict) -> list:
    out, decided = [], False
    for rule in model.STATUS_RULES:
        test = rule["when"] or "none of the above"
        if decided:
            outcome, shown = "not reached", ""
        else:
            hit = rule["when"] is None or evaluate(rule["when"], values)
            outcome = "yes" if hit else "no"
            shown = substitute(rule["when"], values) if rule["when"] else ""
            decided = hit
        out.append({"status": rule["status"], "test": test, "substitution": shown,
                    "outcome": outcome, "meaning": rule["meaning"]})
    return out


def _levers(values: dict) -> list:
    out = []
    for lever in model.LEVERS:
        if values["status"] in lever["statuses"] and holds(lever["when"], values):
            value = evaluate(lever["expr"], values)
            shown = fmt(value, 0 if lever["unit"] == "units" and abs(value) >= 10 else 1)
            out.append({"key": lever["key"], "value": value, "unit": lever["unit"],
                        "text": lever["text"].replace("{value}", shown)})
    return out


def _what_if(sku: SkuInput, params: StopParams, values: dict) -> list:
    minimums = {f.name: f.minimum for f in (*PARAM_FIELDS, *SKU_FIELDS)}
    out = []
    for case in model.WHAT_IF:
        name, amount = case["field"], case["amount"]
        changed = values[name] + amount if case["op"] == "add" else round(values[name] * amount, 6)
        if minimums[name] is not None and changed < minimums[name]:
            continue
        v = evaluate_sku(*with_change(sku, params, name, changed))
        out.append({"key": case["key"], "label": case["label"],
                    "prebuild_needed": v["prebuild_needed"],
                    "change": round(v["prebuild_needed"] - values["prebuild_needed"], 6),
                    "status": v["status"]})
    return out


def explain_sku(sku: SkuInput, params: StopParams) -> dict:
    """The full reasoning behind one SKU's result, as plain JSON-ready data."""
    v = evaluate_sku(sku, params)
    out = {
        "sku_id": sku.id, "sku_name": sku.name, "abc_class": sku.abc_class,
        "status": v["status"],
        "headline": fill(rule_for(v["status"])["headline"], v),
        "action": fill(rule_for(v["status"])["action"], v),
        "drivers": [
            {"key": "demand_to_cover", "label": "Demand to cover", "units": v["demand_to_cover"]},
            {"key": "safety_stock_units", "label": "Safety stock", "units": v["safety_stock_units"]},
            {"key": "current_stock", "label": "Current stock", "units": -v["current_stock"]},
            {"key": "alt_supply", "label": "Alternative supply", "units": -v["alt_supply"]},
        ],
        "steps": _steps(model.SKU_STEPS, v),
        "decision": _decision(v),
        "levers": _levers(v),
        "what_if": _what_if(sku, params, v),
        "warnings": _warnings(model.SKU_WARNINGS, v),
    }
    dates = milestones(params)
    if dates and v["status"] != "COVERED" and v["max_lead_days"] >= 1:
        earliest = dates["ramp_down_start"] - timedelta(days=int(v["max_lead_days"]))
        out["earliest_production_date"] = max(earliest, dates["prebuild_start"]).isoformat()
    return out


def explain_plan(skus: List[SkuInput], params: StopParams) -> dict:
    """The reasoning for the whole plan, plus one explanation per SKU."""
    v = evaluate_plan([evaluate_sku(s, params) for s in skus], params)
    return {
        "model_version": model.MODEL_VERSION,
        "calendar": {k: d.isoformat() for k, d in milestones(params).items()},
        "steps": _steps(model.PLAN_STEPS, v),
        "warnings": _warnings(model.PLAN_WARNINGS, v),
        "assumptions": list(model.ASSUMPTIONS),
        "skus": [explain_sku(s, params) for s in skus],
    }


# ── Rendering ────────────────────────────────────────────────────────────────

def _signed(value: float) -> str:
    return ("+" if value > 0 else "") + fmt(value, 0)


def render_text(e: dict) -> str:
    """One SKU explanation for the terminal."""
    lines = [f"{e['sku_name']} [{e['sku_id']}]  {e['status']}", f"  {e['headline']}", "", "  How it was worked out"]
    for s in e["steps"]:
        lines.append(f"    {s['label']:<24}{fmt(s['value']):>12} {s['unit']}")
        lines.append(f"    {'':<24}= {s['formula']}")
        lines.append(f"    {'':<24}= {s['substitution']}")
    lines += ["", "  Why this status"]
    for d in e["decision"]:
        shown = f"  ({d['substitution']})" if d["substitution"] else ""
        lines.append(f"    {d['status']:<11} {d['test']}{shown}: {d['outcome']}")
    if e["levers"]:
        lines += ["", "  What would change it"] + [f"    * {lever['text']}" for lever in e["levers"]]
    if "earliest_production_date" in e:
        lines.append(f"    * Earliest safe production date: {e['earliest_production_date']}")
    lines += ["", "  What if"]
    for w in e["what_if"]:
        lines.append(f"    {w['label']:<34}{fmt(w['prebuild_needed'], 0):>10} units "
                     f"({_signed(w['change'])})  {w['status']}")
    if e["warnings"]:
        lines += ["", "  Check"] + [f"    ! {w['message']}" for w in e["warnings"]]
    return "\n".join(lines)


def _cell(text) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")


def _md_table(headers: list, rows: list) -> list:
    return ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers),
            *("| " + " | ".join(_cell(c) for c in row) + " |" for row in rows), ""]


def render_markdown(plan: dict, run: dict = None) -> str:
    """The whole plan as a report that can be shared or filed."""
    lines = ["# Planned stop analysis", ""]
    if run:
        lines += [f"Run `{run['run_id']}` on {run['started_at']}. Model version {run['model_version']}, "
                  f"input fingerprint `{run['input_fingerprint']}`.", ""]
    if plan["calendar"]:
        lines += ["## Calendar", ""]
        lines += _md_table(["Milestone", "Date"],
                           [[k.replace("_", " ").capitalize(), d] for k, d in plan["calendar"].items()])
    lines += ["## Capacity", ""]
    lines += _md_table(["Step", "Worked out as", "Result"],
                       [[s["label"], f"`{s['substitution']}`", f"{fmt(s['value'])} {s['unit']}"] for s in plan["steps"]])
    lines += [f"* **Check:** {w['message']}" for w in plan["warnings"]] + ([""] if plan["warnings"] else [])
    for e in plan["skus"]:
        lines += [f"## {_cell(e['sku_name'])} ({e['sku_id']}): {e['status']}", "", e["headline"], ""]
        lines += _md_table(["Step", "Formula", "Worked out as", "Result"],
                           [[s["label"], f"`{s['formula']}`", f"`{s['substitution']}`",
                             f"{fmt(s['value'])} {s['unit']}"] for s in e["steps"]])
        lines += ["**What would change it**", ""] + [f"* {lever['text']}" for lever in e["levers"]]
        if "earliest_production_date" in e:
            lines.append(f"* Earliest safe production date: {e['earliest_production_date']}")
        lines.append("")
        lines += _md_table(["What if", "Pre-build", "Change", "Status"],
                           [[w["label"], fmt(w["prebuild_needed"], 0), _signed(w["change"]), w["status"]]
                            for w in e["what_if"]])
        lines += [f"* **Check:** {w['message']}" for w in e["warnings"]] + ([""] if e["warnings"] else [])
    lines += ["## Assumptions", ""] + [f"* {a}" for a in plan["assumptions"]]
    return "\n".join(lines).rstrip() + "\n"
