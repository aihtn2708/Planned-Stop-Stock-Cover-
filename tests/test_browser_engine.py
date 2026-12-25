"""The browser engine must give the same explanation as the Python engine, word for word."""

import json
import random
import shutil
import subprocess
from dataclasses import asdict
from datetime import date, timedelta
from pathlib import Path

import pytest

from calculator import SkuInput, StopParams, explain_plan
from planned_stop.dataset import DatasetError, load_dataset

ROOT = Path(__file__).resolve().parent.parent
pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="needs Node.js")


def run_node(script: str, data) -> object:
    load = "".join(f"require({json.dumps(str(ROOT / 'static' / f))});" for f in ("model.js", "engine.js"))
    code = f"{load} const input = JSON.parse(require('fs').readFileSync(0, 'utf8')); console.log(JSON.stringify({script}));"
    done = subprocess.run(["node", "-e", code], input=json.dumps(data, default=str),
                          capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def random_case(rng: random.Random) -> tuple:
    params = StopParams(
        stop_days=rng.randint(1, 40), ramp_down_days=rng.randint(0, 6), ramp_up_days=rng.randint(0, 6),
        prebuild_weeks=rng.randint(1, 10), prod_days_per_week=rng.randint(1, 7),
        line_capacity_per_day=rng.choice([0, 500, 2500, 10_000]), safety_stock_days=rng.randint(0, 14),
        downstream_buffer_days=rng.randint(0, 21), tight_margin_days=rng.randint(0, 21),
        stop_start_date=rng.choice([None, date(2027, 1, 1) + timedelta(days=rng.randint(0, 700))]))
    skus = [SkuInput(
        id=f"S{i}", name=f"Product {i}", daily_demand=rng.choice([0, 0.5, rng.randint(1, 3000), round(rng.uniform(1, 900), 2)]),
        current_stock=rng.choice([0, rng.randint(0, 60_000)]), shelf_life_days=rng.randint(1, 400),
        demand_multiplier=rng.choice([1.0, 1.25, 0.8, 1.337]), alt_supply=rng.choice([0, rng.randint(0, 5000)]),
        abc_class=rng.choice("ABC")) for i in range(rng.randint(1, 6))]
    return skus, params


def assert_same(a, b, path="result"):
    if isinstance(a, dict):
        assert a.keys() == b.keys(), path
        for k in a:
            assert_same(a[k], b[k], f"{path}.{k}")
    elif isinstance(a, list):
        assert len(a) == len(b), path
        for i, (x, y) in enumerate(zip(a, b)):
            assert_same(x, y, f"{path}[{i}]")
    elif isinstance(a, (int, float)) and not isinstance(a, bool):
        # Python and JavaScript round exact halves differently in the sixth decimal.
        assert a == pytest.approx(b, abs=1e-4), path
    else:
        assert a == b, path


def test_same_explanation_on_random_cases():
    rng = random.Random(2027)
    cases = [random_case(rng) for _ in range(300)]
    payload = [{"skus": [asdict(s) for s in skus], "params": asdict(params)} for skus, params in cases]
    browser = run_node("input.map(c => PlannedStop.explainPlan(c.skus, c.params))", payload)
    seen = set()
    for (skus, params), theirs in zip(cases, browser):
        ours = json.loads(json.dumps(explain_plan(skus, params), default=str))
        seen |= {e["status"] for e in ours["skus"]}
        assert_same(ours, theirs)
    assert seen == {"OK", "TIGHT", "COVERED", "INFEASIBLE"}


CSV_FILES = {
    "template": (ROOT / "data" / "template" / "skus.csv").read_text(encoding="utf-8"),
    "sample": (ROOT / "data" / "skus_sample.csv").read_text(encoding="utf-8"),
    "excel": "\ufeffSKU code;Product name;Average daily demand (units/day);Current stock (units);Shelf life (days)\r\n"
             "00123;\"Nước mắm; 500ml\";500;0;180\r\n;;;;\r\n",
    "bad rows": "id,name,daily_demand,current_stock,shelf_life_days,abc_class\n"
                "1,Good,10,0,90,\n\n2,Negative,-5,0,90,A\n3,Comma,\"1,500\",0,90,A\n4,Class,5,0,90,Z\n5,,5,0,90,A\n6,Half,5,0,9.5,A\n",
}


@pytest.mark.parametrize("name", CSV_FILES)
def test_csv_import_matches_python(name, tmp_path):
    path = tmp_path / "skus.csv"
    path.write_text(CSV_FILES[name], encoding="utf-8", newline="")
    ours = load_dataset(path)
    theirs = run_node("PlannedStop.readTemplate(input)", CSV_FILES[name])
    assert theirs["kind"] == "skus"
    assert [{**asdict(s), "id": str(s.id)} for s in ours.skus] == theirs["skus"]
    rows = sorted({i.where.replace("SKU row", "Row") for i in ours.errors})
    assert rows == sorted(i.split(" was left out")[0] for i in theirs["issues"])


def test_file_without_known_columns_is_refused_by_both(tmp_path):
    path = tmp_path / "x.csv"
    path.write_text("foo,bar\n1,2\n", encoding="utf-8")
    with pytest.raises(DatasetError):
        load_dataset(path)
    assert run_node("PlannedStop.readTemplate(input)", "foo,bar\n1,2\n")["kind"] == "unknown"


def test_parameters_template_reads_as_the_defaults():
    text = (ROOT / "data" / "template" / "parameters.csv").read_text(encoding="utf-8")
    result = run_node("({...PlannedStop.defaultParams(), ...PlannedStop.readTemplate(input).params})", text)
    assert result == asdict(StopParams())
