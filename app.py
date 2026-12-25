"""
factory_stop_calculator.app
~~~~~~~~~~~~~~~~~~~~~~~~~~~~
Flask web server that serves the interactive HTML calculator and exposes a
REST API for programmatic access.

Endpoints:
    GET  /                      sends the browser to static/index.html
    GET  /data/template/<file>  the input templates
    GET  /api/health            {"status": "ok"}
    GET  /api/schema            JSON Schema for the request body
    GET  /api/metrics           run counters in Prometheus text format
    POST /api/calculate         runs the analysis and returns it as JSON

Usage:
    pip install -r requirements.txt
    python app.py
    then open http://localhost:5000
"""

from __future__ import annotations
import os
from pathlib import Path

from flask import Flask, Response, jsonify, redirect, request, send_from_directory, url_for
from flask_cors import CORS

from planned_stop.dataset import DatasetError, from_payload
from planned_stop.schema import json_schema
from planned_stop.telemetry import METRICS, run_analysis

# ── App setup ────────────────────────────────────────────────────────────────

BASE_DIR   = Path(__file__).parent
STATIC_DIR = BASE_DIR / "static"
TEMPLATE_DIR = BASE_DIR / "data" / "template"

app = Flask(__name__, static_folder=str(STATIC_DIR))
CORS(app)

# ── Routes ───────────────────────────────────────────────────────────────────

@app.route("/")
def index():
    """Serve the interactive HTML calculator."""
    # A redirect keeps the page's relative links working here, on GitHub Pages and from disk.
    return redirect(url_for("static", filename="index.html"))


@app.route("/data/template/<path:name>")
def template_file(name):
    """Serve the input templates."""
    return send_from_directory(TEMPLATE_DIR, name)


@app.route("/api/health")
def health():
    """Simple liveness check."""
    return jsonify({"status": "ok"})


@app.route("/api/schema")
def schema():
    """Describe the request body, so other tools can validate before sending."""
    return jsonify(json_schema())


@app.route("/api/metrics")
def metrics():
    """Counters since this process started."""
    return Response(METRICS.render(), mimetype="text/plain")


@app.route("/api/calculate", methods=["POST"])
def calculate():
    """
    Run the analysis for a list of SKUs.

    Request body: {"params": {...}, "skus": [...], "explain": false}.
    See data/template/example.json for a complete example and /api/schema for the rules.

    Response (200): the summary, plus "run" (id, timings, fingerprint) and "issues".
    With "explain": true it also holds "explanation", the full working for each SKU.

    Response (400): "error" with the first problem and "issues" with all of them.
    """
    body = request.get_json(silent=True)
    if not body:
        METRICS.reject()
        return jsonify({"error": "Request body must be JSON"}), 400
    try:
        data = from_payload(body)
    except DatasetError as exc:
        METRICS.reject()
        return jsonify({"error": str(exc)}), 400

    issues = [i.to_dict() for i in data.issues]
    if data.errors:
        METRICS.reject()
        first = data.errors[0]
        return jsonify({"error": f"{first.where} is invalid: {first.field} {first.message}",
                        "issues": issues}), 400

    analysis = run_analysis(data.skus, data.params, explain=body.get("explain") is True,
                            issues=data.issues, source="api")
    payload = {**analysis.summary.to_dict(), "run": analysis.run, "issues": issues}
    if analysis.explanation:
        payload["explanation"] = analysis.explanation
    response = jsonify(payload)
    response.headers["X-Run-ID"] = analysis.run["run_id"]
    return response


# ── Error handlers ───────────────────────────────────────────────────────────

@app.errorhandler(404)
def not_found(e):
    return jsonify({"error": "Not found"}), 404


@app.errorhandler(405)
def method_not_allowed(e):
    return jsonify({"error": "Method not allowed"}), 405


# ── Entry point ──────────────────────────────────────────────────────────────

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    debug = os.environ.get("FLASK_DEBUG", "0") == "1"
    print(f"  Factory Stop Calculator API: http://localhost:{port}")
    app.run(host="0.0.0.0", port=port, debug=debug)
