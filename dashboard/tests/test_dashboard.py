import math

import pytest

from geosentry.config import Settings
from geosentry.model import PlaceholderModel, sigmoid
from geosentry.pipeline import Pipeline
from geosentry.simulator import RUN_SECONDS, FlumeSimulator
from geosentry.store import Store
from geosentry.telemetry import FEATURES, FLAG_BUZZER_ON, FLAG_IMU_FAULT, Reading, utc_now
from geosentry.web import create_app

# A dry, still bed (baseline orientation) and a failing one, as raw node values.
CALM = dict(moisture_analog=2600, raindrop_analog=4095, rain_digital=0, vibration_state=0, tilt_roll=1.2, tilt_pitch=24.0)
FAILING = dict(moisture_analog=1400, raindrop_analog=1800, rain_digital=1, vibration_state=30, tilt_roll=1.2, tilt_pitch=33.0)


def reading(seq: int = 1, **values) -> Reading:
    fields = dict(node_id="N1", seq=seq, timestamp=utc_now(), yaw=181.0, accel_x=-3.99, accel_y=0.2, accel_z=8.96, **CALM)
    fields.update(values)
    return Reading(**fields)


@pytest.fixture
def settings(tmp_path):
    return Settings(db_path=tmp_path / "test.db")


@pytest.fixture
def pipeline(settings):
    store = Store(settings.database)
    yield Pipeline(settings, store, PlaceholderModel())
    store.close()


def test_shap_values_add_up_to_the_model_output():
    model = PlaceholderModel()
    x = {"soil_moisture_pct": 91.0, "rain_intensity_pct": 70.0, "tilt_change_deg": 3.2, "vibration_count": 2.0}
    e = model.explain(x)
    assert math.isclose(sigmoid(e.base_value + sum(e.shap_values.values())), model.predict_proba(x))
    assert math.isclose(sum(abs(v) for v in e.contribution_percent().values()), 100.0)


def test_missing_tilt_contributes_nothing():
    e = PlaceholderModel().explain({"soil_moisture_pct": 50.0, "rain_intensity_pct": 10.0, "tilt_change_deg": None, "vibration_count": 0.0})
    assert e.shap_values["tilt_change_deg"] == 0.0


def test_shap_only_runs_at_or_above_the_warning_threshold(pipeline):
    calm = pipeline.process(reading(1))
    assert calm["risk_status"] == "NORMAL"
    assert calm["explanation"] is None and calm["alert_source"] is None

    failing = pipeline.process(reading(2, **FAILING))
    assert failing["risk_status"] == "WARNING"
    assert failing["alert_source"] == "model"
    assert {c["sensor_name"] for c in failing["explanation"]["contributions"]} == set(FEATURES)
    stored = pipeline.store.latest_explanation()
    assert stored["reading_id"] == failing["reading_id"]
    assert math.isclose(stored["output_value"], failing["explanation"]["output_value"])


def test_tilt_is_measured_from_the_first_reading(pipeline):
    pipeline.process(reading(1, tilt_pitch=24.0))
    assert pipeline.process(reading(2, tilt_pitch=27.5))["tilt_change_deg"] == pytest.approx(3.5)
    assert pipeline.process(reading(3, flags=FLAG_IMU_FAULT))["tilt_change_deg"] is None


def test_node_buzzer_is_logged_even_when_the_model_is_calm(pipeline):
    event = pipeline.process(reading(1, flags=FLAG_BUZZER_ON))
    assert event["risk_status"] == "NORMAL" and event["alert_source"] == "edge"


def test_out_of_range_readings_are_dropped(pipeline):
    assert pipeline.process(reading(1, moisture_analog=5000)) is None
    assert pipeline.process(reading(2, tilt_pitch=float("nan"))) is None
    assert pipeline.rejected == 2
    assert pipeline.store.count() == 0


def test_dashboards_receive_each_processed_reading(pipeline):
    subscription = pipeline.subscribe()
    event = pipeline.process(reading(1))
    assert subscription.get_nowait()["reading_id"] == event["reading_id"]
    pipeline.unsubscribe(subscription)


def test_a_simulated_flume_run_escalates_then_resets(pipeline, settings):
    simulator = FlumeSimulator(settings, seed=7)
    step = 2.0
    statuses = [pipeline.process(simulator.step(step))["risk_status"] for _ in range(int((RUN_SECONDS + 20) / step))]
    assert pipeline.rejected == 0
    assert statuses[0] == "NORMAL"
    assert "WATCH" in statuses and "WARNING" in statuses
    assert statuses[-1] == "NORMAL"  # the next run has started on a dry, still bed


def test_api_endpoints(settings):
    app = create_app(settings, start_source=False)
    pipeline = app.extensions["geosentry"]
    pipeline.process(reading(1))
    pipeline.process(reading(2, **FAILING))
    client = app.test_client()

    assert client.get("/").status_code == 200
    assert client.get("/history").status_code == 200
    assert client.get("/api/health").get_json()["status"] == "online"

    state = client.get("/api/state").get_json()
    assert state["latest"]["risk_status"] == "WARNING"
    assert [p["seq"] for p in state["series"]] == [1, 2]
    assert state["last_explanation"]["reading_id"] == state["latest"]["reading_id"]
    assert state["shap_summary"]["count"] == 1

    warning = client.get("/api/history?status=warning").get_json()
    assert warning["total"] == 1
    assert warning["rows"][0]["top_driver"] == "tilt_change_deg"
    assert client.get("/api/history?status=all").get_json()["total"] == 2
    assert client.get("/api/history?status=nope").status_code == 400

    lines = client.get("/api/history.csv").get_data(as_text=True).strip().splitlines()
    assert lines[0].startswith("reading_id,timestamp,")
    assert len(lines) == 3


def test_pages_open_light_with_a_switch_to_dark(settings):
    client = create_app(settings, start_source=False).test_client()
    for page in ("/", "/history"):
        html = client.get(page).get_data(as_text=True)
        assert '<html lang="en" data-theme="light">' in html  # light for everyone, whatever the OS setting
        assert 'data-theme-value="light" aria-pressed="true"' in html
        assert 'data-theme-value="dark" aria-pressed="false"' in html
