"""The CLI, the API and the run records."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from app import app
from planned_stop import telemetry
from planned_stop.dataset import load_dataset

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE = ROOT / "data" / "template"


def cli(*args):
    return subprocess.run([sys.executable, "cli.py", *map(str, args)], cwd=ROOT, capture_output=True,
                          text=True, encoding="utf-8", env={"PYTHONIOENCODING": "utf-8", "PATH": ""})


@pytest.fixture
def client():
    return app.test_client()


@pytest.fixture
def example():
    return json.loads((TEMPLATE / "example.json").read_text())


# ── CLI ──────────────────────────────────────────────────────────

def test_cli_explains_one_sku():
    done = cli("--input", TEMPLATE / "planned_stop_template.xlsx", "--explain", "SKU-002")
    assert done.returncode == 0, done.stderr
    assert "Why this status" in done.stdout and "Chilled soup 400ml [SKU-002]" in done.stdout
    assert "[SKU-001]" not in done.stdout


def test_cli_flags_win_over_the_file():
    done = cli("--input", TEMPLATE, "--stop-days", 21, "--json")
    assert json.loads(done.stdout)["effective_stop_days"] == 27


def test_cli_old_flags_still_work():
    done = cli("--skus", "data/skus_sample.csv", "--downstream-buffer", 10, "--json")
    assert json.loads(done.stdout)["skus_total"] == 8


def test_cli_leaves_out_bad_rows_or_stops_when_strict(tmp_path):
    path = tmp_path / "skus.csv"
    path.write_text("id,name,daily_demand,current_stock,shelf_life_days\n1,A,5,0,90\n2,B,oops,0,90\n")
    done = cli("--skus", path)
    assert done.returncode == 0 and "Rows left out           : 1" in done.stdout and "SKU row 3" in done.stderr
    assert cli("--skus", path, "--strict").returncode == 1


def test_cli_stops_on_a_bad_parameter():
    done = cli("--sample", "--stop-days", 0)
    assert done.returncode == 1 and "below the minimum" in done.stderr


def test_cli_writes_report_and_run_log(tmp_path):
    report, log = tmp_path / "plan.md", tmp_path / "runs.jsonl"
    for _ in range(2):
        assert cli("--sample", "--report", report, "--run-log", log).returncode == 0
    runs = [json.loads(line) for line in log.read_text().splitlines()]
    assert len(runs) == 2 and runs[0]["run_id"] != runs[1]["run_id"]
    assert runs[0]["input_fingerprint"] == runs[1]["input_fingerprint"]
    assert runs[1]["run_id"] in report.read_text(encoding="utf-8")


# ── API ──────────────────────────────────────────────────────────

def test_api_result_and_explanation(client, example):
    plain = client.post("/api/calculate", json=example)
    assert plain.status_code == 200 and "explanation" not in plain.json
    assert plain.headers["X-Run-ID"] == plain.json["run"]["run_id"]
    full = client.post("/api/calculate", json={**example, "explain": True}).json
    assert [e["status"] for e in full["explanation"]["skus"]] == [r["status"] for r in full["sku_results"]]


def test_api_lists_every_problem(client, example):
    example["skus"][0]["daily_demand"] = -1
    example["skus"][1].pop("name")
    reply = client.post("/api/calculate", json=example)
    assert reply.status_code == 400
    assert "SKU at index 0" in reply.json["error"] and len(reply.json["issues"]) == 2


@pytest.mark.parametrize("body", [None, [], [1], {"skus": []}, {"skus": [1]}, {"params": 5, "skus": [{}]}])
def test_api_refuses_malformed_bodies(client, body):
    assert client.post("/api/calculate", json=body).status_code == 400


def test_page_scripts_templates_and_schema_are_served(client):
    page = client.get("/", follow_redirects=True)
    assert page.status_code == 200 and b"Show the working" in page.data
    for url in ("/static/model.js", "/static/engine.js", "/static/app.js", "/static/theme.js", "/static/style.css",
                "/static/fonts/manrope-latin.woff2", "/data/template/planned_stop_template.xlsx", "/api/schema"):
        assert client.get(url).status_code == 200, url
    assert client.get("/data/template/../../app.py").status_code == 404


def test_metrics_count_runs_and_refusals(client, example, monkeypatch):
    monkeypatch.setattr(telemetry, "METRICS", telemetry.Metrics())
    monkeypatch.setattr("app.METRICS", telemetry.METRICS)
    client.post("/api/calculate", json=example)
    client.post("/api/calculate", json={"skus": []})
    text = client.get("/api/metrics").text
    assert "planned_stop_runs_total 1" in text and "planned_stop_rejected_total 1" in text
    assert 'planned_stop_skus_total{status="INFEASIBLE"} 1' in text


# ── Run records ──────────────────────────────────────────────────

def test_run_record_holds_no_product_data():
    data = load_dataset(TEMPLATE)
    record = json.dumps(telemetry.run_analysis(data.skus, data.params, explain=True).run)
    assert not any(s.name in record or str(s.id) in record for s in data.skus)


def test_fingerprint_changes_with_the_input_only():
    a, b = load_dataset(TEMPLATE), load_dataset(TEMPLATE)
    assert telemetry.fingerprint(a.skus, a.params) == telemetry.fingerprint(b.skus, b.params)
    b.skus[0].current_stock += 1
    assert telemetry.fingerprint(a.skus, a.params) != telemetry.fingerprint(b.skus, b.params)


def test_unwritable_run_log_does_not_lose_the_result(tmp_path):
    data = load_dataset(TEMPLATE)
    assert telemetry.run_analysis(data.skus, data.params, run_log=tmp_path).summary.skus_total == 3
