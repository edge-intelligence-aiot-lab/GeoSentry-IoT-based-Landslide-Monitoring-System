"""Flask app: the pages of Table 3.6 and the JSON / SSE micro-services behind them (manuscript 3.3.4.1)."""

from __future__ import annotations

import csv
import io
import json
import queue
import threading
from datetime import datetime, timedelta, timezone

from flask import Flask, Response, abort, jsonify, render_template, request

from .config import DASHBOARD_DIR, Settings
from .model import load_model
from .pipeline import Pipeline
from .simulator import FlumeSimulator
from .store import HISTORY_FILTERS, Store
from .telemetry import utc_now

CSV_COLUMNS = (
    "reading_id", "timestamp", "node_id", "seq", "source",
    "moisture_analog", "raindrop_analog", "rain_digital", "vibration_state",
    "tilt_roll", "tilt_pitch", "accel_z", "flags", "rssi", "snr",
    "soil_moisture_pct", "rain_intensity_pct", "tilt_change_deg", "slope_angle_deg", "rainfall_mm",
    "inference_id", "risk_probability", "risk_status", "model_name", "processing_ms",
    "alert_source", "top_driver", "top_driver_percent",
)


def make_source(settings: Settings):
    """What feeds the pipeline: the synthetic flume run, or the node's live uplinks from ChirpStack."""
    if settings.source == "lorawan":
        from .lorawan import MqttSource  # needs paho-mqtt, which the simulator does not

        return MqttSource(settings)
    return FlumeSimulator(settings)


def create_app(settings: Settings | None = None, *, start_source: bool = True) -> Flask:
    settings = settings or Settings.from_env()
    app = Flask(__name__, template_folder=str(DASHBOARD_DIR / "templates"), static_folder=str(DASHBOARD_DIR / "static"))
    model = load_model(settings.model_dir)
    store = Store(settings.database)
    pipeline = Pipeline(settings, store, model)
    source = make_source(settings)
    app.extensions["geosentry"] = pipeline
    app.extensions["geosentry_source"] = source

    if start_source:
        stop = threading.Event()
        threading.Thread(target=source.run, args=(pipeline.process, stop), name=f"{settings.source}-source", daemon=True).start()

    def history_filter() -> str:
        status = request.args.get("status", "all")
        if status not in HISTORY_FILTERS:
            abort(400, f"status must be one of: {', '.join(HISTORY_FILTERS)}")
        return status

    @app.context_processor
    def page_context() -> dict:
        return {"simulated": settings.source == "sim", "model": model}

    @app.get("/")
    def live():
        return render_template("index.html", page="live")

    @app.get("/history")
    def history():
        return render_template("history.html", page="history")

    @app.get("/api/health")
    def health():
        return jsonify(
            status="online",
            source=settings.source,
            model=model.name,
            warn_threshold=pipeline.warn_threshold,
            readings=store.count(),
            rejected=pipeline.rejected,
            started_at=pipeline.started_at,
            mqtt=source.status() if settings.source == "lorawan" else None,
        )

    @app.get("/api/state")
    def state():
        minutes = min(max(request.args.get("minutes", 10, type=int), 1), 120)
        since = (datetime.now(timezone.utc) - timedelta(minutes=minutes)).isoformat(timespec="milliseconds")
        return jsonify(
            server_time=utc_now(),
            config=pipeline.public_config(),
            latest=pipeline.latest,
            series=store.series(since.replace("+00:00", "Z")),
            last_explanation=store.latest_explanation(model.name),
            shap_summary=store.shap_summary(pipeline.started_at, model.name),
        )

    @app.get("/api/stream")
    def stream():
        subscription = pipeline.subscribe()

        def events():
            try:
                yield "retry: 3000\n\n"
                while True:
                    try:
                        event = subscription.get(timeout=15)
                    except queue.Empty:
                        yield ": keep-alive\n\n"  # also lets the server notice a closed tab
                        continue
                    yield f"event: reading\ndata: {json.dumps(event)}\n\n"
            finally:
                pipeline.unsubscribe(subscription)

        return Response(
            events(), mimetype="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
        )

    @app.get("/api/history")
    def history_api():
        status = history_filter()
        limit = min(max(request.args.get("limit", 50, type=int), 1), 500)
        offset = max(request.args.get("offset", 0, type=int), 0)
        rows, total = store.history(status, limit, offset)
        return jsonify(rows=rows, total=total, limit=limit, offset=offset, status=status)

    @app.get("/api/history.csv")
    def history_csv():
        status = history_filter()

        def lines():
            buffer = io.StringIO()
            writer = csv.writer(buffer, lineterminator="\n")
            writer.writerow(CSV_COLUMNS)
            for row in store.iter_history(status):
                writer.writerow([row[c] for c in CSV_COLUMNS])
                if buffer.tell() > 64_000:
                    yield buffer.getvalue()
                    buffer.seek(0)
                    buffer.truncate()
            yield buffer.getvalue()

        filename = f"geosentry-{settings.source}-{status}-{datetime.now():%Y%m%d-%H%M%S}.csv"
        return Response(lines(), mimetype="text/csv", headers={"Content-Disposition": f'attachment; filename="{filename}"'})

    return app
