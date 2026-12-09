"""The dashboard's copy of the team's XGBoost model (model/, written by tools/export_model.py).

The reference numbers come from the Model_Training branch at commit 30ce1d5: Explainable_AI/SHAP_xai.py,
explain_reading(), with Model/xgboost/xgboost.joblib. Update them when the model is exported again.
"""

import dataclasses
import math

import pytest

from geosentry.config import Settings
from geosentry.model import INPUTS, load_model
from geosentry.telemetry import FLAG_IMU_FAULT, FeatureExtractor, Reading, inclination, utc_now

# (soil moisture, slope angle, rainfall) -> P(landslide) and the SHAP value of each input, in probability.
REFERENCE = [
    ((0.85, 45, 240), 0.999978, {"Soil_Moisture": 0.242143, "Slope_Angle": 0.154475, "Rainfall": 0.103408}),
    ((0.62, 21, 219), 0.357423, {"Soil_Moisture": -0.003191, "Slope_Angle": -0.211237, "Rainfall": 0.0719}),
    ((None, 45, 240), 0.999537, {"Soil_Moisture": 0.093873, "Slope_Angle": 0.253894, "Rainfall": 0.151817}),
    ((0.61, 24.0, None), 0.159836, {"Soil_Moisture": -0.09114, "Slope_Angle": -0.190324, "Rainfall": -0.058651}),
]
BASE_VALUE = 0.499952  # E[P(landslide)] over the 1600 training rows


@pytest.fixture(scope="module")
def model():
    return load_model()


def test_the_dashboard_serves_the_model_branch_xgboost(model):
    assert model.name == "xgboost-30ce1d5"
    assert model.features == ("Soil_Moisture", "Slope_Angle", "Rainfall")
    assert model.threshold == 0.12
    assert model.background.shape == (1600, 3)


@pytest.mark.parametrize(("values", "probability", "shap"), REFERENCE)
def test_predictions_and_shap_match_the_model_branch(model, values, probability, shap):
    x = dict(zip(model.features, values))
    assert model.predict_proba(x) == pytest.approx(probability, abs=2e-6)
    e = model.explain(x)
    assert e.base_value == pytest.approx(BASE_VALUE, abs=2e-6)
    for name, value in shap.items():
        assert e.shap_values[name] == pytest.approx(value, abs=2e-6)
    assert e.output_value == pytest.approx(model.predict_proba(x), abs=1e-9)  # SHAP adds up to the prediction
    assert e.feature_values == x  # a missing input stays None
    assert math.isclose(sum(abs(v) for v in e.contribution_percent().values()), 100.0)


def test_model_inputs_come_from_the_dashboard_measures(model):
    measures = {"soil_moisture_pct": 62.0, "slope_angle_deg": 24.5, "rainfall_mm": None, "tilt_change_deg": 0.4}
    assert model.inputs(measures) == {"Soil_Moisture": pytest.approx(0.62), "Slope_Angle": 24.5, "Rainfall": None}
    assert set(model.features) <= set(INPUTS)
    assert [i["measure"] for i in model.public()["inputs"]] == ["soil_moisture_pct", "slope_angle_deg", "rainfall_mm"]


def test_slope_angle_is_the_node_inclination():
    assert inclination(0.0, 0.0) == pytest.approx(0.0)
    assert inclination(0.0, 30.0) == pytest.approx(30.0)
    assert inclination(-30.0, 0.0) == pytest.approx(30.0)
    assert inclination(1.2, 24.0) == pytest.approx(24.03, abs=0.01)
    extractor = FeatureExtractor(Settings().calibration)
    r = Reading(node_id="N1", seq=1, timestamp=utc_now(), moisture_analog=2600, raindrop_analog=4095, rain_digital=0,
                vibration_state=0, tilt_roll=0.0, tilt_pitch=30.0, yaw=0.0, accel_x=-4.9, accel_y=0.0, accel_z=8.5)
    assert extractor(r)["slope_angle_deg"] == pytest.approx(30.0)
    assert extractor(dataclasses.replace(r, flags=FLAG_IMU_FAULT))["slope_angle_deg"] is None


def test_warning_defaults_to_the_model_threshold_and_watch_to_half_of_it():
    assert Settings().thresholds(0.12) == (0.06, 0.12)
    assert Settings(warn_threshold=0.3).thresholds(0.12) == (0.15, 0.3)
    assert Settings(warn_threshold=0.3, watch_threshold=0.2).thresholds(0.12) == (0.2, 0.3)
    assert Settings.from_env({"GEOSENTRY_WARN_THRESHOLD": "0.25"}).thresholds(0.12) == (0.125, 0.25)
    with pytest.raises(ValueError):
        Settings(watch_threshold=0.2).thresholds(0.12)  # watch above the warning level
    with pytest.raises(ValueError):
        Settings(warn_threshold=1.5)
