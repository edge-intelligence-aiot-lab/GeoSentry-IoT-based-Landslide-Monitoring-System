import math
import sqlite3

import pytest

from geosentry.config import Settings
from geosentry.model import load_model
from geosentry.pipeline import Pipeline
from geosentry.simulator import RUN_SECONDS, FlumeSimulator
from geosentry.store import Store
from geosentry.telemetry import FLAG_BUZZER_ON, FLAG_IMU_FAULT, Reading, utc_now
from geosentry.web import create_app

# A dry, still bed (baseline orientation) and a failing one, as raw node values.
CALM = dict(moisture_analog=2600, raindrop_analog=4095, rain_digital=0, vibration_state=0, tilt_roll=1.2, tilt_pitch=24.0)
FAILING = dict(moisture_analog=1400, raindrop_analog=1800, rain_digital=1, vibration_state=30, tilt_roll=1.2, tilt_pitch=33.0)


def reading(seq: int = 1, **values) -> Reading:
    fields = dict(node_id="N1", seq=seq, timestamp=utc_now(), yaw=181.0, accel_x=-3.99, accel_y=0.2, accel_z=8.96, **CALM)
    fields.update(values)
    return Reading(**fields)


@pytest.fixture(scope="module")
def model():
    return load_model()


@pytest.fixture
def settings(tmp_path):
    return Settings(db_path=tmp_path / "test.db")


@pytest.fixture
def pipeline(settings, model):
    store = Store(settings.database)
    yield Pipeline(settings, store, model)
    store.close()


def test_shap_only_runs_at_or_above_the_warning_threshold(pipeline):
    assert pipeline.warn_threshold == pipeline.model.threshold
    calm = pipeline.process(reading(1))
    assert calm["risk_status"] == "NORMAL"
    assert calm["explanation"] is None and calm["alert_source"] is None

    failing = pipeline.process(reading(2, **FAILING))
    assert failing["risk_status"] == "WARNING"
    assert failing["alert_source"] == "model"
    e = failing["explanation"]
    assert [c["sensor_name"] for c in e["contributions"]] == ["Soil_Moisture", "Slope_Angle", "Rainfall"]
    assert e["output_value"] == pytest.approx(failing["risk_probability"], abs=1e-9)
    stored = pipeline.store.latest_explanation(pipeline.model.name)
    assert stored["reading_id"] == failing["reading_id"]
    assert math.isclose(stored["output_value"], e["output_value"])
    assert pipeline.store.latest_explanation("another-model") is None  # never shown on another model's scale


def test_the_model_sees_soil_moisture_slope_and_rainfall(pipeline):
    event = pipeline.process(reading(1))
    inputs = event["inputs"]
    assert inputs["Soil_Moisture"] == pytest.approx(event["soil_moisture_pct"] / 100)
    assert inputs["Slope_Angle"] == pytest.approx(24.03, abs=0.01)  # the bed's inclination, not the tilt change
    assert inputs["Rainfall"] is None  # the node has no rain gauge yet


def test_an_imu_fault_leaves_tilt_and_slope_missing(pipeline):
    pipeline.process(reading(1, tilt_pitch=24.0))
    assert pipeline.process(reading(2, tilt_pitch=27.5))["tilt_change_deg"] == pytest.approx(3.5)
    faulted = pipeline.process(reading(3, **dict(FAILING, flags=FLAG_IMU_FAULT)))
    assert faulted["tilt_change_deg"] is None and faulted["slope_angle_deg"] is None
    slope = next(c for c in faulted["explanation"]["contributions"] if c["sensor_name"] == "Slope_Angle")
    assert slope["feature_value"] is None  # explained as a missing input, not as 0 degrees


def test_node_buzzer_is_logged_even_when_the_model_is_calm(pipeline):
    event = pipeline.process(reading(1, flags=FLAG_BUZZER_ON))
    assert event["risk_status"] == "NORMAL" and event["alert_source"] == "edge"


def test_out_of_range_readings_are_dropped(pipeline):
    assert pipeline.process(reading(1, moisture_analog=5000)) is None
    assert pipeline.process(reading(2, tilt_pitch=float("nan"))) is None
    assert pipeline.process(reading(3, rainfall_mm=-1.0)) is None
    assert pipeline.rejected == 3
    assert pipeline.store.count() == 0


def test_dashboards_receive_each_processed_reading(pipeline):
    subscription = pipeline.subscribe()
    event = pipeline.process(reading(1))
    assert subscription.get_nowait()["reading_id"] == event["reading_id"]
    pipeline.unsubscribe(subscription)


def test_a_simulated_flume_run_escalates_then_resets(pipeline, settings):
    simulator = FlumeSimulator(settings, seed=7)
    step = 2.0
    events = [pipeline.process(simulator.step(step)) for _ in range(int((RUN_SECONDS + 20) / step))]
    statuses = [e["risk_status"] for e in events]
    assert pipeline.rejected == 0
    assert statuses[0] == "NORMAL"
    assert "WARNING" in statuses
    assert statuses[-1] == "NORMAL"  # the next run has started on a dry bed
    rainfall = [e["rainfall_mm"] for e in events]
    assert rainfall[0] == 0.0 and max(rainfall) > 200  # the simulator reports rainfall in mm


def test_an_older_database_gets_the_new_columns(tmp_path, model):
    path = tmp_path / "old.db"
    Store(path).close()
    with sqlite3.connect(path) as db:  # the table as the first version created it
        db.execute("ALTER TABLE sensor_telemetry DROP COLUMN rainfall_mm")
        db.execute("ALTER TABLE sensor_telemetry DROP COLUMN slope_angle_deg")
    store = Store(path)
    Pipeline(Settings(db_path=path), store, model).process(reading(1))
    rows, total = store.history("all", 10, 0)
    assert total == 1 and rows[0]["slope_angle_deg"] == pytest.approx(24.03, abs=0.01)
    store.close()


def test_api_endpoints(settings):
    app = create_app(settings, start_source=False)
    pipeline = app.extensions["geosentry"]
    pipeline.process(reading(1))
    pipeline.process(reading(2, **FAILING))
    client = app.test_client()

    assert client.get("/").status_code == 200
    assert client.get("/history").status_code == 200
    health = client.get("/api/health").get_json()
    assert (health["status"], health["model"], health["warn_threshold"]) == ("online", "xgboost-30ce1d5", 0.12)

    state = client.get("/api/state").get_json()
    assert state["latest"]["risk_status"] == "WARNING"
    assert [p["seq"] for p in state["series"]] == [1, 2]
    assert state["series"][0]["slope_angle_deg"] == pytest.approx(24.03, abs=0.01)
    assert state["last_explanation"]["reading_id"] == state["latest"]["reading_id"]
    assert state["shap_summary"]["count"] == 1
    assert (state["config"]["warn_threshold"], state["config"]["watch_threshold"]) == (0.12, 0.06)
    assert [i["feature"] for i in state["config"]["model"]["inputs"]] == ["Soil_Moisture", "Slope_Angle", "Rainfall"]

    warning = client.get("/api/history?status=warning").get_json()
    assert warning["total"] == 1
    assert warning["rows"][0]["top_driver"] == "Soil_Moisture"
    assert client.get("/api/history?status=all").get_json()["total"] == 2
    assert client.get("/api/history?status=nope").status_code == 400

    lines = client.get("/api/history.csv").get_data(as_text=True).strip().splitlines()
    assert lines[0].startswith("reading_id,timestamp,")
    assert "slope_angle_deg,rainfall_mm" in lines[0]
    assert len(lines) == 3


def test_pages_open_light_with_a_switch_to_dark(settings):
    client = create_app(settings, start_source=False).test_client()
    for page in ("/", "/history"):
        html = client.get(page).get_data(as_text=True)
        assert '<html lang="en" data-theme="light">' in html  # light for everyone, whatever the OS setting
        assert 'data-theme-value="light" aria-pressed="true"' in html
        assert 'data-theme-value="dark" aria-pressed="false"' in html
