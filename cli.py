"""
factory_stop_calculator.cli
~~~~~~~~~~~~~~~~~~~~~~~~~~~~
Command-line interface for batch calculation.

Usage:
    python cli.py --help
    python cli.py --input data/template/planned_stop_template.xlsx --explain
    python cli.py --input data/template --report plan.md
    python cli.py --skus data/skus_sample.csv --stop-days 21 --prebuild-weeks 6
    python cli.py --skus data/skus_sample.csv --output results.csv

Input can be the Excel template, a folder with skus.csv and parameters.csv, one
SKU CSV, or a JSON file. data/template holds a ready-made copy of each.
"""

from __future__ import annotations
import argparse
import csv
import json
import logging
import sys
import tempfile
from pathlib import Path

from planned_stop.dataset import Dataset, DatasetError, load_dataset
from planned_stop.explain import render_markdown, render_text
from planned_stop.schema import PARAM_FIELDS, parse_record
from planned_stop.telemetry import run_analysis


SAMPLE_CSV = """id,name,daily_demand,current_stock,shelf_life_days,demand_multiplier,alt_supply,abc_class
1,Product A,500,3500,180,1.0,0,A
2,Product B,200,1200,60,1.2,0,B
3,Product C,1000,5000,365,1.0,2000,A
4,Product D,800,4000,90,1.0,0,A
5,Product E,50,800,365,1.0,0,C
"""

STATUS_ICONS = {
    "OK":         "✅",
    "COVERED":    "🟢",
    "TIGHT":      "⚠️ ",
    "INFEASIBLE": "🔴",
}


def write_results_csv(result, path: Path) -> None:
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow([
            "SKU ID", "SKU Name", "ABC", "Eff. Days",
            "Demand to Cover", "Safety Stock", "Pre-Build Needed",
            "Shelf Life Req. (d)", "Shelf Life Avail. (d)", "Margin (d)",
            "Status", "Action",
        ])
        for r in result.sku_results:
            writer.writerow([
                r.sku_id, r.sku_name, r.abc_class, r.effective_days,
                round(r.demand_to_cover), round(r.safety_stock_units),
                round(r.prebuild_needed),
                round(r.shelf_life_required), r.shelf_life_available,
                round(r.shelf_margin),
                r.status, r.action,
            ])


def print_summary(result, plan, left_out=0) -> None:
    sep = "─" * 62
    print(f"\n{sep}")
    print("  FACTORY PLANNED STOP IMPACT: SUMMARY")
    print(sep)
    print(f"  Effective stop days     : {result.effective_stop_days}")
    print(f"  Total pre-build units   : {result.total_prebuild_units:,.0f}")
    print(f"  Production days req.    : {result.production_days_required:.1f}")
    print(f"  Production days avail.  : {result.production_days_available:.1f}")
    cap_ok = "✅ OK" if result.capacity_ok else "🔴 GAP"
    print(f"  Capacity utilisation    : {result.capacity_utilisation_pct:.1f}%  {cap_ok}")
    print(f"  SKUs at risk            : {result.skus_at_risk} / {result.skus_total}")
    if left_out:
        print(f"  Rows left out           : {left_out}  (see the errors above)")
    print(sep)
    print()

    for r, explained in zip(result.sku_results, plan["skus"]):
        icon = STATUS_ICONS.get(r.status, "  ")
        margin_str = (f"+{r.shelf_margin:.0f}d" if r.shelf_margin >= 0 else f"{r.shelf_margin:.0f}d")
        print(f"  {icon} [{r.abc_class}] {r.sku_name}")
        print(f"       Pre-build: {r.prebuild_needed:>9,.0f} units  |  "
              f"Shelf margin: {margin_str:>5}  |  Status: {r.status}")
        print(f"       {r.action}")
        for w in explained["warnings"]:
            print(f"       ! {w['message']}")
        print()
    for w in plan["warnings"]:
        print(f"  ! {w['message']}")
    print(sep)


def sample_dataset() -> Dataset:
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "sample.csv"
        path.write_text(SAMPLE_CSV, encoding="utf-8")
        return load_dataset(path)


def apply_overrides(data: Dataset, args) -> None:
    """Command-line parameters win over the ones in the input file."""
    given = {f.name: getattr(args, f.name) for f in PARAM_FIELDS if getattr(args, f.name) is not None}
    values, issues = parse_record(given, PARAM_FIELDS, "command line")
    data.issues += issues
    for name in given:
        setattr(data.params, name, values[name])


def fail(message: str) -> None:
    print(f"Error: {message}", file=sys.stderr)
    sys.exit(1)


def main() -> None:
    parser = argparse.ArgumentParser(description="FMCG Factory Planned Stop Impact Calculator (CLI)")

    g = parser.add_mutually_exclusive_group(required=True)
    g.add_argument("--input", "--skus", metavar="PATH", type=Path,
                   help="Excel template, SKU CSV, JSON file, or a folder with skus.csv and parameters.csv.")
    g.add_argument("--sample", action="store_true",
                   help="Run with built-in sample data (5 SKUs).")
    g.add_argument("--generate-csv", metavar="PATH", type=Path,
                   help="Write a sample CSV template and exit.")

    p = parser.add_argument_group("planned stop parameters", "These win over the values in the input file.")
    for f in PARAM_FIELDS:
        flags = ["--" + f.name.replace("_", "-")]
        if f.name == "downstream_buffer_days":
            flags.insert(0, "--downstream-buffer")
        default = "" if f.default is None else f" Default {f.default}."
        p.add_argument(*flags, dest=f.name, metavar=f.type.upper(), help=f.description.rstrip(".") + "." + default)

    out = parser.add_argument_group("output")
    out.add_argument("--explain", metavar="SKU", nargs="?", const="*",
                     help="Show the working for every SKU, or for one SKU code.")
    out.add_argument("--report", metavar="MD", type=Path,
                     help="Write the full explanation to a Markdown file.")
    out.add_argument("--output", metavar="CSV", type=Path, help="Write results to this CSV file.")
    out.add_argument("--json", action="store_true", help="Print results as JSON instead of a table.")
    out.add_argument("--strict", action="store_true",
                     help="Stop if any SKU row is invalid instead of leaving it out.")
    out.add_argument("--run-log", metavar="JSONL", type=Path,
                     help="Append a record of this run (timings, counts, input fingerprint) to this file.")
    out.add_argument("--verbose", action="store_true", help="Show run timings on stderr.")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING, format="%(message)s")

    if args.generate_csv:
        args.generate_csv.write_text(SAMPLE_CSV, encoding="utf-8")
        print(f"Sample CSV written to {args.generate_csv}")
        return

    try:
        data = sample_dataset() if args.sample else load_dataset(args.input)
    except DatasetError as exc:
        fail(str(exc))
    apply_overrides(data, args)

    for issue in data.issues:
        print(f"  {issue}", file=sys.stderr)
    if any(i.where in ("parameters", "command line") for i in data.errors):
        fail("fix the parameters above and run again.")
    if args.strict and data.errors:
        fail("the input has errors and --strict is on.")
    if not data.skus:
        fail("no valid SKUs loaded.")
    if args.explain not in (None, "*") and args.explain not in {str(s.id) for s in data.skus}:
        fail(f"no SKU with code '{args.explain}'.")

    analysis = run_analysis(data.skus, data.params, explain=True, issues=data.issues,
                            source="cli", run_log=args.run_log)
    result, plan = analysis.summary, analysis.explanation
    chosen = [e for e in plan["skus"] if args.explain in ("*", str(e["sku_id"]))]

    if args.json:
        payload = {**result.to_dict(), "run": analysis.run, "issues": [i.to_dict() for i in data.issues]}
        if args.explain:
            payload["explanation"] = {**plan, "skus": chosen}
        print(json.dumps(payload, indent=2))
    else:
        left_out = len({i.where for i in data.errors})
        print_summary(result, plan, left_out)
        for e in chosen:
            print("\n" + render_text(e))

    notes = sys.stderr if args.json else sys.stdout
    if args.output:
        write_results_csv(result, args.output)
        print(f"Results written to {args.output}", file=notes)
    if args.report:
        args.report.write_text(render_markdown(plan, analysis.run), encoding="utf-8")
        print(f"Report written to {args.report}", file=notes)


if __name__ == "__main__":
    main()
