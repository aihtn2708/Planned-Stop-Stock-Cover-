"""
Instrumentation: what ran, on which input, how long it took and what came out.

Every analysis gets a run record. The record holds counts, totals and a
fingerprint of the input, never SKU names or volumes per SKU, so a run log can be
shared without sharing the plan. Two runs with the same fingerprint and model
version used the same input and give the same result.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
import time
import uuid
from collections import Counter
from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

from .engine import SkuInput, StopParams, SummaryResult, calculate_all
from .explain import explain_plan
from .model import MODEL_VERSION
from .schema import Issue

log = logging.getLogger("planned_stop")
RUN_LOG_ENV = "PLANNED_STOP_RUN_LOG"
_lock = threading.Lock()


def fingerprint(skus: List[SkuInput], params: StopParams) -> str:
    """A short hash of the input. 500 and 500.0 count as the same value."""
    def plain(record) -> dict:
        return {k: float(v) if isinstance(v, (int, float)) and k != "id" else str(v)
                for k, v in asdict(record).items()}
    text = json.dumps([plain(params), [plain(s) for s in skus]], sort_keys=True)
    return hashlib.sha256(text.encode()).hexdigest()[:16]


class Metrics:
    """Running totals since the process started, in Prometheus text format."""

    def __init__(self):
        self.runs = 0
        self.seconds = 0.0
        self.rejected = 0
        self.skus = Counter()
        self.warnings = Counter()

    def record(self, run: dict) -> None:
        with _lock:
            self.runs += 1
            self.seconds += run["duration_ms"] / 1000
            self.skus.update(run["status_counts"])
            self.warnings.update(run["warning_counts"])

    def reject(self) -> None:
        with _lock:
            self.rejected += 1

    def render(self) -> str:
        with _lock:
            lines = [
                "# HELP planned_stop_runs_total Analyses completed.",
                "# TYPE planned_stop_runs_total counter",
                f"planned_stop_runs_total {self.runs}",
                "# HELP planned_stop_rejected_total Requests refused because the input was not valid.",
                "# TYPE planned_stop_rejected_total counter",
                f"planned_stop_rejected_total {self.rejected}",
                "# HELP planned_stop_run_seconds Time spent on analyses.",
                "# TYPE planned_stop_run_seconds summary",
                f"planned_stop_run_seconds_sum {self.seconds:.6f}",
                f"planned_stop_run_seconds_count {self.runs}",
                "# HELP planned_stop_skus_total SKUs analysed, by status.",
                "# TYPE planned_stop_skus_total counter",
                *(f'planned_stop_skus_total{{status="{k}"}} {n}' for k, n in sorted(self.skus.items())),
                "# HELP planned_stop_warnings_total Warnings raised, by code.",
                "# TYPE planned_stop_warnings_total counter",
                *(f'planned_stop_warnings_total{{code="{k}"}} {n}' for k, n in sorted(self.warnings.items())),
            ]
        return "\n".join(lines) + "\n"


METRICS = Metrics()


def write_run_log(run: dict, path) -> None:
    """Append the run record as one JSON line."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with _lock, open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(run) + "\n")


class Analysis:
    """The result of one instrumented run."""

    def __init__(self, summary: SummaryResult, explanation: Optional[dict], run: dict):
        self.summary = summary
        self.explanation = explanation
        self.run = run


def run_analysis(skus: List[SkuInput], params: StopParams, *, explain: bool = False,
                 issues: List[Issue] = (), source: str = "library", run_log=None) -> Analysis:
    """
    Calculate, optionally explain, and record the run.

    The record goes to the metrics, to the "planned_stop" logger and, when run_log
    or the PLANNED_STOP_RUN_LOG environment variable is set, to a JSON lines file.
    """
    started, clock = datetime.now(timezone.utc), time.perf_counter()
    stages = {}

    @contextmanager
    def stage(name):
        t = time.perf_counter()
        yield
        stages[name] = round((time.perf_counter() - t) * 1000, 3)

    with stage("calculate"):
        summary = calculate_all(skus, params)
    explanation = None
    if explain:
        with stage("explain"):
            explanation = explain_plan(skus, params)

    run = {
        "run_id": uuid.uuid4().hex[:12],
        "started_at": started.isoformat(timespec="seconds"),
        "source": source,
        "model_version": MODEL_VERSION,
        "input_fingerprint": fingerprint(skus, params),
        "skus_total": len(skus),
        "status_counts": dict(Counter(r.status for r in summary.sku_results)),
        "warning_counts": dict(Counter(
            [*summary.warnings, *(code for r in summary.sku_results for code in r.warnings)])),
        "input_errors": sum(i.level == "error" for i in issues),
        "input_warnings": sum(i.level == "warning" for i in issues),
        "total_prebuild_units": summary.total_prebuild_units,
        "capacity_utilisation_pct": summary.capacity_utilisation_pct,
        "capacity_ok": summary.capacity_ok,
        "stage_ms": stages,
        "duration_ms": round((time.perf_counter() - clock) * 1000, 3),
    }
    METRICS.record(run)
    log.info("run %s: %d SKUs in %.1f ms, statuses %s",
             run["run_id"], run["skus_total"], run["duration_ms"], run["status_counts"])

    target = run_log or os.environ.get(RUN_LOG_ENV)
    if target:
        try:
            write_run_log(run, target)
        except OSError as exc:      # a full disk must not cost the planner the result
            log.warning("run log %s could not be written: %s", target, exc)
    return Analysis(summary, explanation, run)
