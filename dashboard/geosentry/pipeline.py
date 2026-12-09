"""Ingest pipeline: validate -> features -> inference -> conditional SHAP -> store -> push to open dashboards."""

from __future__ import annotations

import contextlib
import logging
import queue
import threading
import time
from dataclasses import asdict

from .config import Settings
from .store import Store, explanation_payload
from .telemetry import FLAG_BUZZER_ON, FeatureExtractor, InvalidReading, Reading, utc_now, validate

log = logging.getLogger(__name__)


class Pipeline:
    def __init__(self, settings: Settings, store: Store, model) -> None:
        self.settings = settings
        self.store = store
        self.model = model
        self.watch_threshold, self.warn_threshold = settings.thresholds(model.threshold)
        self.features = FeatureExtractor(settings.calibration)
        self.started_at = utc_now()
        self.rejected = 0
        self.latest: dict | None = None
        self._lock = threading.Lock()
        self._subscribers: set[queue.Queue] = set()
        self._subscribers_lock = threading.Lock()

    def risk_status(self, probability: float) -> str:
        if probability >= self.warn_threshold:
            return "WARNING"
        if probability >= self.watch_threshold:
            return "WATCH"
        return "NORMAL"

    def process(self, reading: Reading) -> dict | None:
        """Run one reading through the pipeline. Returns the event sent to dashboards, or None if it was dropped."""
        with self._lock:
            started = time.perf_counter()
            try:
                validate(reading)
            except InvalidReading as exc:
                self.rejected += 1
                log.warning("dropped reading %s #%s: %s", reading.node_id, reading.seq, exc)
                return None
            measures = self.features(reading)
            inputs = self.model.inputs(measures)
            probability = self.model.predict_proba(inputs)
            status = self.risk_status(probability)
            # Conditional XAI (manuscript 3.3.2.1): SHAP only runs once the warning threshold is crossed.
            explanation = self.model.explain(inputs) if status == "WARNING" else None
            processing_ms = (time.perf_counter() - started) * 1000.0
            edge_alarm = bool(reading.flags & FLAG_BUZZER_ON)
            alert_source = "+".join(n for n, on in (("model", explanation is not None), ("edge", edge_alarm)) if on)
            reading_id, inference_id = self.store.record(
                reading,
                measures,
                probability=probability,
                status=status,
                model_name=self.model.name,
                explanation=explanation,
                alert_source=alert_source or None,
                processing_ms=processing_ms,
                inferred_at=utc_now(),
            )
            event = {
                # The same fields as a row of Store.series(), so the browser can append it to its charts.
                "reading_id": reading_id,
                "timestamp": reading.timestamp,
                "node_id": reading.node_id,
                "seq": reading.seq,
                "flags": reading.flags,
                "risk_probability": probability,
                "risk_status": status,
                **measures,
                # Extra detail for the live view.
                "inputs": inputs,  # what the model saw, by its own input names; None = missing
                "source": reading.source,
                "rssi": reading.rssi,
                "snr": reading.snr,
                "raw": {
                    "moisture_analog": reading.moisture_analog,
                    "raindrop_analog": reading.raindrop_analog,
                    "rain_digital": reading.rain_digital,
                    "vibration_state": reading.vibration_state,
                    "tilt_roll": reading.tilt_roll,
                    "tilt_pitch": reading.tilt_pitch,
                    "accel_z": reading.accel_z,
                },
                "inference_id": inference_id,
                "processing_ms": processing_ms,
                "alert_source": alert_source or None,
                "explanation": None
                if explanation is None
                else explanation_payload(
                    inference_id=inference_id,
                    reading_id=reading_id,
                    timestamp=reading.timestamp,
                    risk_probability=probability,
                    base_value=explanation.base_value,
                    contributions=explanation.contributions(),
                ),
            }
            self.latest = event
        self._publish(event)
        return event

    def public_config(self) -> dict:
        s = self.settings
        return {
            "source": s.source,
            "warn_threshold": self.warn_threshold,
            "watch_threshold": self.watch_threshold,
            "sample_interval_s": s.sample_interval_s,
            "started_at": self.started_at,
            "model": self.model.public(),
            "edge": {
                "soil_moisture_pct": s.calibration.soil_percent(s.edge.soil_wet_raw),
                "tilt_change_deg": s.edge.tilt_warn_deg,
                "vibration_count": s.edge.vib_warn_count,
            },
            "calibration": asdict(s.calibration),
        }

    # Push to dashboards (Server-Sent Events).

    def subscribe(self) -> queue.Queue:
        q: queue.Queue = queue.Queue(maxsize=256)
        with self._subscribers_lock:
            self._subscribers.add(q)
        return q

    def unsubscribe(self, q: queue.Queue) -> None:
        with self._subscribers_lock:
            self._subscribers.discard(q)

    def _publish(self, event: dict) -> None:
        with self._subscribers_lock:
            subscribers = list(self._subscribers)
        for q in subscribers:
            try:
                q.put_nowait(event)
            except queue.Full:  # a stalled browser: drop its oldest event instead of blocking ingest
                with contextlib.suppress(queue.Empty):
                    q.get_nowait()
                with contextlib.suppress(queue.Full):
                    q.put_nowait(event)
