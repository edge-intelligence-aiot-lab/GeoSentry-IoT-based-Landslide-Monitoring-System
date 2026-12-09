"""SQLite storage laid out as the ERD in manuscript Figure 3.6.

The four tables and their ERD columns are kept as drawn (DATETIME and VARCHAR become SQLite TEXT). Columns
marked "added" are extra fields the dashboard and the post-simulation audit need; add them to the ERD figure
if you keep them.
"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Iterator, Mapping
from pathlib import Path

from .model import Explanation
from .telemetry import Reading

SCHEMA = """
CREATE TABLE IF NOT EXISTS sensor_telemetry (
    reading_id         INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp          TEXT    NOT NULL,  -- ISO-8601 UTC
    moisture_analog    INTEGER NOT NULL,
    raindrop_analog    INTEGER NOT NULL,
    vibration_state    INTEGER NOT NULL,  -- SW-420 pulses in the sample interval
    tilt_pitch         REAL    NOT NULL,
    tilt_roll          REAL    NOT NULL,
    accel_z            REAL    NOT NULL,
    node_id            TEXT    NOT NULL,  -- added
    seq                INTEGER NOT NULL,  -- added: node frame counter
    rain_digital       INTEGER NOT NULL,  -- added
    flags              INTEGER NOT NULL,  -- added: node fault / buzzer bits
    rssi               REAL,              -- added: LoRaWAN uplink metadata
    snr                REAL,              -- added
    soil_moisture_pct  REAL    NOT NULL,  -- added: values computed at ingest (telemetry.MEASURES)
    rain_intensity_pct REAL    NOT NULL,  -- added
    tilt_change_deg    REAL,              -- added: NULL when the node reports an IMU fault
    source             TEXT    NOT NULL,  -- added: 'simulated' or 'lorawan'
    slope_angle_deg    REAL,              -- added: node inclination; NULL on an IMU fault
    rainfall_mm        REAL               -- added: rainfall since the run started; NULL without a rain gauge
);
CREATE TABLE IF NOT EXISTS ml_inference (
    inference_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    reading_id       INTEGER NOT NULL UNIQUE REFERENCES sensor_telemetry (reading_id),
    timestamp        TEXT    NOT NULL,
    risk_probability REAL    NOT NULL,
    risk_status      TEXT    NOT NULL,  -- NORMAL, WATCH or WARNING
    model_name       TEXT    NOT NULL,  -- added
    base_value       REAL,              -- added: SHAP base value E[P]; NULL when SHAP did not run
    processing_ms    REAL    NOT NULL   -- added: validation + inference + SHAP time
);
CREATE TABLE IF NOT EXISTS shap_contributions (
    shap_id              INTEGER PRIMARY KEY AUTOINCREMENT,
    inference_id         INTEGER NOT NULL REFERENCES ml_inference (inference_id),
    sensor_name          TEXT    NOT NULL,
    contribution_percent REAL    NOT NULL,  -- signed share of the total |SHAP|
    shap_value           REAL    NOT NULL,  -- added: in probability (log-odds for the old placeholder-logistic-v0 rows)
    feature_value        REAL               -- added: the model input; NULL when it was missing
);
CREATE TABLE IF NOT EXISTS system_alerts (
    alert_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    reading_id   INTEGER NOT NULL UNIQUE REFERENCES sensor_telemetry (reading_id),
    timestamp    TEXT    NOT NULL,
    alert_source TEXT    NOT NULL  -- 'model', 'edge' (node buzzer) or 'model+edge'
);
CREATE INDEX IF NOT EXISTS idx_telemetry_time ON sensor_telemetry (timestamp);
CREATE INDEX IF NOT EXISTS idx_shap_inference ON shap_contributions (inference_id);
"""

# Columns added after the first databases were created. CREATE TABLE IF NOT EXISTS leaves an existing table as it
# is, so an older database gets them here, at the end of the table as in SCHEMA. Its earlier rows hold NULL.
ADDED_COLUMNS = {"sensor_telemetry": (("slope_angle_deg", "REAL"), ("rainfall_mm", "REAL"))}

# History filters. Only these fixed fragments are ever placed into SQL text.
HISTORY_FILTERS = {
    "all": "",
    "elevated": "WHERE i.risk_status IN ('WATCH', 'WARNING')",
    "warning": "WHERE i.risk_status = 'WARNING'",
    "alerts": "WHERE a.alert_id IS NOT NULL",
}

_HISTORY_FROM = """
FROM sensor_telemetry t
JOIN ml_inference i ON i.reading_id = t.reading_id
LEFT JOIN system_alerts a ON a.reading_id = t.reading_id
"""

_TOP_DRIVER = """(SELECT s.{column} FROM shap_contributions s WHERE s.inference_id = i.inference_id
    ORDER BY ABS(s.contribution_percent) DESC LIMIT 1)"""

_HISTORY_SELECT = f"""
SELECT t.reading_id, t.timestamp, t.node_id, t.seq, t.source,
       t.moisture_analog, t.raindrop_analog, t.rain_digital, t.vibration_state,
       t.tilt_roll, t.tilt_pitch, t.accel_z, t.flags, t.rssi, t.snr,
       t.soil_moisture_pct, t.rain_intensity_pct, t.tilt_change_deg, t.slope_angle_deg, t.rainfall_mm,
       i.inference_id, i.risk_probability, i.risk_status, i.model_name, i.processing_ms,
       a.alert_source,
       {_TOP_DRIVER.format(column="sensor_name")} AS top_driver,
       {_TOP_DRIVER.format(column="contribution_percent")} AS top_driver_percent
{_HISTORY_FROM}"""


def explanation_payload(
    *, inference_id: int, reading_id: int, timestamp: str, risk_probability: float, base_value: float, contributions: list[dict]
) -> dict:
    """The one JSON shape the dashboard receives for a SHAP explanation, live or from the database."""
    return {
        "inference_id": inference_id,
        "reading_id": reading_id,
        "timestamp": timestamp,
        "risk_probability": risk_probability,
        "base_value": base_value,
        "output_value": base_value + sum(c["shap_value"] for c in contributions),
        "contributions": contributions,
    }


class Store:
    """One SQLite connection shared by the ingest thread and the web threads, serialised by a lock."""

    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            self._db.execute("PRAGMA journal_mode = WAL")
            self._db.execute("PRAGMA foreign_keys = ON")
            self._db.executescript(SCHEMA)
            for table, columns in ADDED_COLUMNS.items():
                have = {row["name"] for row in self._db.execute(f"PRAGMA table_info({table})")}
                for name, kind in columns:
                    if name not in have:
                        self._db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")
            self._db.commit()

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def record(
        self,
        reading: Reading,
        measures: Mapping[str, float | None],
        *,
        probability: float,
        status: str,
        model_name: str,
        explanation: Explanation | None,
        alert_source: str | None,
        processing_ms: float,
        inferred_at: str,
    ) -> tuple[int, int]:
        """Store one processed reading across the four tables in a single transaction."""
        with self._lock, self._db:
            reading_id = self._db.execute(
                """INSERT INTO sensor_telemetry (timestamp, moisture_analog, raindrop_analog, vibration_state,
                       tilt_pitch, tilt_roll, accel_z, node_id, seq, rain_digital, flags, rssi, snr,
                       soil_moisture_pct, rain_intensity_pct, tilt_change_deg, source, slope_angle_deg, rainfall_mm)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    reading.timestamp, reading.moisture_analog, reading.raindrop_analog, reading.vibration_state,
                    reading.tilt_pitch, reading.tilt_roll, reading.accel_z, reading.node_id, reading.seq,
                    reading.rain_digital, reading.flags, reading.rssi, reading.snr,
                    measures["soil_moisture_pct"], measures["rain_intensity_pct"], measures["tilt_change_deg"],
                    reading.source, measures["slope_angle_deg"], measures["rainfall_mm"],
                ),
            ).lastrowid
            inference_id = self._db.execute(
                """INSERT INTO ml_inference (reading_id, timestamp, risk_probability, risk_status, model_name,
                       base_value, processing_ms)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (
                    reading_id, inferred_at, probability, status, model_name,
                    explanation.base_value if explanation else None, processing_ms,
                ),
            ).lastrowid
            if explanation is not None:
                self._db.executemany(
                    """INSERT INTO shap_contributions (inference_id, sensor_name, contribution_percent, shap_value,
                           feature_value)
                       VALUES (?, ?, ?, ?, ?)""",
                    [
                        (inference_id, c["sensor_name"], c["contribution_percent"], c["shap_value"], c["feature_value"])
                        for c in explanation.contributions()
                    ],
                )
            if alert_source:
                self._db.execute(
                    "INSERT INTO system_alerts (reading_id, timestamp, alert_source) VALUES (?, ?, ?)",
                    (reading_id, inferred_at, alert_source),
                )
        return reading_id, inference_id

    def count(self) -> int:
        with self._lock:
            return self._db.execute("SELECT COUNT(*) FROM sensor_telemetry").fetchone()[0]

    def series(self, since: str, limit: int = 3000) -> list[dict]:
        """Readings with their predictions since an ISO timestamp, oldest first, for the live charts."""
        with self._lock:
            rows = self._db.execute(
                """SELECT t.reading_id, t.timestamp, t.node_id, t.seq, t.flags, i.risk_probability, i.risk_status,
                          t.soil_moisture_pct, t.rain_intensity_pct, t.tilt_change_deg,
                          t.vibration_state AS vibration_count, t.slope_angle_deg, t.rainfall_mm
                   FROM sensor_telemetry t JOIN ml_inference i ON i.reading_id = t.reading_id
                   WHERE t.timestamp >= ? ORDER BY t.reading_id DESC LIMIT ?""",
                (since, limit),
            ).fetchall()
        return [dict(r) for r in reversed(rows)]

    def history(self, status: str, limit: int, offset: int) -> tuple[list[dict], int]:
        """One page of the ledger, newest first, plus the total row count for the filter."""
        where = HISTORY_FILTERS[status]
        with self._lock:
            total = self._db.execute(f"SELECT COUNT(*) {_HISTORY_FROM} {where}").fetchone()[0]
            rows = self._db.execute(
                f"{_HISTORY_SELECT} {where} ORDER BY t.reading_id DESC LIMIT ? OFFSET ?", (limit, offset)
            ).fetchall()
        return [dict(r) for r in rows], total

    def iter_history(self, status: str, chunk: int = 1000) -> Iterator[dict]:
        """Every ledger row for a filter, newest first, fetched in chunks so a long export never blocks ingest."""
        where = HISTORY_FILTERS[status]
        clause = f"{where} {'AND' if where else 'WHERE'} t.reading_id < ?"
        before = 2**63 - 1
        while True:
            with self._lock:
                rows = self._db.execute(
                    f"{_HISTORY_SELECT} {clause} ORDER BY t.reading_id DESC LIMIT ?", (before, chunk)
                ).fetchall()
            if not rows:
                return
            yield from (dict(r) for r in rows)
            before = rows[-1]["reading_id"]

    def latest_explanation(self, model_name: str) -> dict | None:
        """The most recent SHAP explanation stored for this model, if any (another model's is on another scale)."""
        with self._lock:
            head = self._db.execute(
                """SELECT i.inference_id, i.reading_id, t.timestamp, i.risk_probability, i.base_value
                   FROM ml_inference i JOIN sensor_telemetry t ON t.reading_id = i.reading_id
                   WHERE i.base_value IS NOT NULL AND i.model_name = ? ORDER BY i.inference_id DESC LIMIT 1""",
                (model_name,),
            ).fetchone()
            if head is None:
                return None
            parts = self._db.execute(
                """SELECT sensor_name, feature_value, shap_value, contribution_percent
                   FROM shap_contributions WHERE inference_id = ? ORDER BY shap_id""",
                (head["inference_id"],),
            ).fetchall()
        return explanation_payload(**dict(head), contributions=[dict(p) for p in parts])

    def shap_summary(self, since: str, model_name: str) -> dict:
        """Mean |SHAP| per model input over this model's explanations computed since an ISO timestamp."""
        with self._lock:
            rows = self._db.execute(
                """SELECT s.sensor_name, AVG(ABS(s.shap_value)) AS mean_abs, COUNT(*) AS n
                   FROM shap_contributions s JOIN ml_inference i ON i.inference_id = s.inference_id
                   WHERE i.timestamp >= ? AND i.model_name = ? GROUP BY s.sensor_name""",
                (since, model_name),
            ).fetchall()
        return {
            "since": since,
            "count": max((r["n"] for r in rows), default=0),
            "mean_abs_shap": {r["sensor_name"]: r["mean_abs"] for r in rows},
        }
