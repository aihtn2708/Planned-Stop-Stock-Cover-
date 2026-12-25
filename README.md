# FMCG Factory Planned Stop Impact Calculator

Plan your pre-build strategy before a factory planned stop, quickly and accurately.

![The calculator showing how many units to build and by when](docs/preview.png)

A Python tool with a Flask API, a CLI and an interactive web page for FMCG supply-chain planners. Give it the planned stop and your SKU data, and it works out:

- **Pre-build quantities** for each SKU
- **Shelf-life feasibility** (INFEASIBLE / TIGHT / OK / COVERED)
- **Capacity utilisation** across the pre-build window
- **The working behind every number**, what would change it, and what to double-check

---

## Quick Start

### 1. Interactive Web Calculator (no server needed)

Open `static/index.html` in any browser. Nothing to install, it works offline, and your data stays in the browser tab.

1. Edit the parameters, and results update as you type.
2. Under **Your products**, load a filled-in `skus.csv` or `parameters.csv`, or edit the table.
3. Press **Why?** next to a product to see its full working.
4. Export the results as CSV, or the full working as JSON.

The page follows your device's light or dark setting. The button in the top bar switches it and remembers your choice.

The web page reads CSV files. For the Excel template, use the CLI or save the SKUs sheet as CSV UTF-8.

---

### 2. Python CLI

Requires Python 3.10 or newer. Only Excel files need an extra package (`openpyxl`, included in `requirements.txt`).

```bash
# Run the ready-made template and show the working for every SKU
python cli.py --input data/template/planned_stop_template.xlsx --explain

# Show the working for one SKU
python cli.py --input data/template --explain SKU-002

# Write a full report to share with the team
python cli.py --input data/template --report plan.md

# Use your own SKU CSV and save the results
python cli.py --skus data/skus_sample.csv --output results.csv

# Change any parameter. Flags win over the input file.
python cli.py --sample --stop-days 21 --stop-start-date 2027-03-01

# JSON output
python cli.py --sample --json | jq '.sku_results[].status'
```

Rows with a problem are listed and left out of the totals. Add `--strict` to stop instead.

---

### 3. Flask Web API

```bash
# Install dependencies
pip install -r requirements.txt

# Start the server
python app.py
# http://localhost:5000
```

The server opens the web page at `/` and runs the analysis at `/api/calculate`.

---

## Input Template

`data/template` holds the same example in every format the engine reads. Copy one and replace the example rows.

| File | Use it for |
|---|---|
| `planned_stop_template.xlsx` | Filling in by hand. Limits are checked as you type, and a Row check column shows what is missing. |
| `skus.csv` and `parameters.csv` | Exports from an ERP or planning system |
| `example.json` | Calling the API |
| `input.schema.json` | Checking a payload before you send it |

### SKU fields

| Field | Type | Required | Description |
|---|---|---|---|
| `id` | text or int | Yes | Unique SKU code. Letters and leading zeros are kept. |
| `name` | text | Yes | Product name |
| `daily_demand` | number | Yes | Average units sold per calendar day |
| `current_stock` | number | Yes | Units on hand now at the factory or DC |
| `shelf_life_days` | int | Yes | Usable shelf life of goods made today |
| `demand_multiplier` | number | No | Seasonal or promo uplift (default 1.0) |
| `alt_supply` | number | No | Units from a co-packer or sister plant (default 0) |
| `abc_class` | A, B, C | No | Default B |

Common column names such as `sku_code`, `stock_on_hand` or `Shelf life (days)` are recognised too. Extra columns are ignored and reported.

---

## Planned Stop Parameters

| Parameter | CLI flag | Default | Description |
|---|---|---|---|
| `stop_days` | `--stop-days` | 14 | Hard-stop calendar days with zero output |
| `ramp_down_days` | `--ramp-down-days` | 3 | Days before the stop at reduced output |
| `ramp_up_days` | `--ramp-up-days` | 3 | Days after restart before full yield |
| `prebuild_weeks` | `--prebuild-weeks` | 4 | Weeks available to build stock ahead |
| `prod_days_per_week` | `--prod-days-per-week` | 5 | Production days per week in the pre-build window |
| `line_capacity_per_day` | `--line-capacity-per-day` | 10000 | Incremental units per day above normal demand production |
| `safety_stock_days` | `--safety-stock-days` | 7 | Days of demand cover to hold after restart |
| `downstream_buffer_days` | `--downstream-buffer` | 14 | Transit days from factory gate to consumer (DC + retail) |
| `tight_margin_days` | `--tight-margin-days` | 14 | A shelf-life margin below this is flagged TIGHT |
| `stop_start_date` | `--stop-start-date` | none | First day with zero output. Adds calendar dates to the plan. |

**Effective Stop Days** = `ramp_down_days` + `stop_days` + `ramp_up_days`

---

## Status Classifications

| Status | Meaning | Action |
|---|---|---|
| 🟢 **COVERED** | Current stock is sufficient, no pre-build needed | Monitor weekly in the run-up |
| ✅ **OK** | Pre-build is feasible and shelf life has comfortable headroom | Spread production across the window and enforce FIFO |
| ⚠️ **TIGHT** | Shelf life is feasible but the margin is under the tight threshold | Delay production start and apply strict FIFO |
| 🔴 **INFEASIBLE** | Shelf life is too short to pre-build from week 0 | Source from a co-packer or accept a planned stockout with sign-off |

---

## How the Engine Explains Itself

The formulas are written as data in `planned_stop/model.py`. The engine evaluates those expressions and the explanation prints the same ones, so the working you read is the calculation that ran. The web page uses the same definitions through a generated file.

For the chilled soup in the template, the engine reports INFEASIBLE and shows why:

```
Pre-build needed    = max(0, gross_requirement - supply_available)
                    = max(0, 6,480 - 1,200)
                    = 5,280 units

Shelf-life margin   = shelf_life_days - shelf_life_required
                    = 60 - 62
                    = -2 days

What would change it
  * Start production no more than 26 days before ramp-down and shelf life holds.
  * A shelf life of 76 days or more would move this SKU to OK.
  * An extra 5,280 units from a co-packer or sister plant would remove the pre-build.
```

Each explanation has these parts:

| Part | Question it answers |
|---|---|
| `headline` | What is the result? |
| `drivers` | Which demand and which stock make up the number? |
| `steps` | How was each value worked out? |
| `decision` | Which rule set the status, and which did not apply? |
| `levers` | What would change the answer? |
| `what_if` | What happens if one input moves? |
| `warnings` | What should be double-checked? |

### Assumptions

- Normal production keeps up with normal demand until ramp-down starts.
- Ramp-down and ramp-up days count as zero output, which is cautious.
- Demand is flat at the adjusted daily rate.
- Shelf life is tested on the first unit built, on day one of the window.
- All pre-build shares one pool of spare capacity.
- Alternative supply arrives in time and in full.

### Changing a formula or a field

Edit `planned_stop/model.py` (formulas, rules, wording) or `planned_stop/schema.py` (fields and limits), then rebuild the derived files:

```bash
python -m planned_stop.build
```

Run the same command after changing a script or style in `static`, so that browsers load the new version right away. The tests fail if you forget this step.

---

## Run Records and Metrics

Every analysis gets a run record: a run id, the time per stage, the count of each status and warning, the totals, and a fingerprint of the input. Two runs with the same fingerprint and model version used the same input. Records hold no SKU codes, names or volumes per SKU.

```bash
# Append one JSON line per run
python cli.py --input data/template --run-log runs.jsonl

# The same for the API server
PLANNED_STOP_RUN_LOG=runs.jsonl python app.py
```

`GET /api/metrics` gives running totals in Prometheus text format. The counters start again when the server restarts, and each server process keeps its own.

---

## REST API Reference

Base URL: `http://localhost:5000`

| Endpoint | Returns |
|---|---|
| `GET /api/health` | `{"status": "ok"}` |
| `GET /api/schema` | JSON Schema for the request body |
| `GET /api/metrics` | Run counters |
| `POST /api/calculate` | The analysis |

### POST /api/calculate

**Request body:**

```json
{
  "params": {
    "stop_days": 14,
    "ramp_down_days": 3,
    "ramp_up_days": 3,
    "prebuild_weeks": 4,
    "prod_days_per_week": 5,
    "line_capacity_per_day": 10000,
    "safety_stock_days": 7,
    "downstream_buffer_days": 14
  },
  "skus": [
    {
      "id": 1,
      "name": "Product A",
      "daily_demand": 500,
      "current_stock": 3500,
      "shelf_life_days": 180,
      "demand_multiplier": 1.0,
      "alt_supply": 0,
      "abc_class": "A"
    }
  ],
  "explain": true
}
```

**Response (200)**, shortened. `explanation` is included only when `explain` is true:

```json
{
  "effective_stop_days": 20,
  "total_prebuild_units": 10000.0,
  "production_days_required": 1.0,
  "production_days_available": 20,
  "capacity_utilisation_pct": 5.0,
  "skus_at_risk": 0,
  "skus_infeasible": 0,
  "skus_total": 1,
  "sku_results": [
    {
      "sku_id": 1,
      "sku_name": "Product A",
      "abc_class": "A",
      "effective_days": 20,
      "adjusted_daily_demand": 500.0,
      "demand_to_cover": 10000.0,
      "safety_stock_units": 3500.0,
      "prebuild_needed": 10000.0,
      "shelf_life_required": 62.0,
      "shelf_life_available": 180,
      "shelf_margin": 118.0,
      "shelf_life_ok": true,
      "status": "OK",
      "action": "Pre-build 10,000 units spread across the 4-week pre-build window. Enforce FIFO rotation.",
      "warnings": []
    }
  ],
  "capacity_ok": true,
  "warnings": [],
  "issues": [],
  "run": { "run_id": "1a26d6ced741", "input_fingerprint": "21eac0c3097f9617", "duration_ms": 1.1 },
  "explanation": { "steps": [], "assumptions": [], "skus": [] }
}
```

**Response (400)** gives the first problem in `error` and all of them in `issues`:

```json
{
  "error": "SKU at index 0 is invalid: daily_demand -1 is below the minimum of 0",
  "issues": [
    { "level": "error", "where": "SKU at index 0", "field": "daily_demand", "message": "-1 is below the minimum of 0" }
  ]
}
```

---

## Project Structure

```
Planned-Stop-Stock-Cover-/
├── planned_stop/
│   ├── model.py          # Formulas, status rules, levers and warnings, as data
│   ├── schema.py         # Every input field, its limits and its description
│   ├── engine.py         # Evaluates the model
│   ├── explain.py        # Builds the working, as JSON, text or Markdown
│   ├── text.py           # Number formatting and sentences
│   ├── dataset.py        # Loads and checks Excel, CSV and JSON input
│   ├── telemetry.py      # Run records and metrics
│   └── build.py          # Regenerates the templates and static/model.js
├── calculator.py         # Public imports
├── app.py                # Flask web server and REST API
├── cli.py                # Command-line interface
├── static/
│   ├── index.html        # Web page
│   ├── style.css         # Colors, type and layout, in light and dark
│   ├── theme.js          # Light and dark switch
│   ├── app.js            # Reads the inputs and draws the page
│   ├── fonts/            # Manrope and DM Serif Display, both under the Open Font License
│   ├── engine.js         # Runs the model in the browser
│   └── model.js          # Generated, do not edit
├── data/
│   ├── template/         # Ready-to-fill input templates
│   └── skus_sample.csv   # 8-SKU sample dataset
└── tests/
```

---

## Running Tests

```bash
pip install -r requirements-dev.txt

# Run all tests
pytest tests/ -v

# With coverage report
pytest tests/ -v --cov=planned_stop --cov-report=term-missing
```

The browser tests also need Node.js and are skipped without it.

---

## Use Cases

| Scenario | How to use |
|---|---|
| Quick planning check | Open `static/index.html`, adjust parameters, read KPIs |
| Batch analysis across many SKUs | `python cli.py --input your_file.xlsx --output results.csv` |
| Explain a result to the team | `python cli.py --input your_file.xlsx --report plan.md` |
| Integrate into an existing planning tool | POST to `/api/calculate` from your system |
| Sensitivity testing | Change `--stop-days`, `--prebuild-weeks` and other flags on the CLI |
| Import as a Python library | `from calculator import calculate_all, explain_sku, StopParams, SkuInput` |

---

## License

MIT, free to use, modify, and distribute.
