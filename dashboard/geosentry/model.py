"""Landslide risk model and its SHAP explanation (manuscript 3.3.3.3 and 3.3.2.1).

The model is the team's XGBoost classifier from the Model_Training branch (Model/xgboost). tools/export_model.py
copies it into model/: the same trees in XGBoost's JSON format, its alarm threshold, and the training rows that
serve as the SHAP background. The dashboard never loads the branch's joblib file (a pickle).

The pipeline and the pages depend on this contract only:

    model.inputs(measures)  -> the model's inputs, from the values the dashboard computed for a reading
    model.predict_proba(x)  -> P(landslide), 0..1
    model.explain(x)        -> Explanation, with base_value + sum(shap_values) == P(landslide)

SHAP is computed the way Explainable_AI/SHAP_xai.py (Model_Training branch) computes it: exact Shapley values of
the probability, with every training row as the background (interventional SHAP, the shap library's Exact
explainer with an Independent masker). With three inputs that takes 2^3 = 8 coalitions, so it is done here with
numpy, without the shap library. A missing input stays missing (NaN) wherever the model sees it, as in
SHAP_xai.py, so the explanation also shows what the gap itself did to the score.
"""

from __future__ import annotations

import itertools
import json
import math
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import xgboost as xgb

from .config import DASHBOARD_DIR

DEFAULT_MODEL_DIR = DASHBOARD_DIR / "model"

Values = Mapping[str, float | None]

# How each model input is computed from the dashboard's measures (telemetry.FeatureExtractor): (measure, factor).
# The team still has to agree on this mapping (README, "Model inputs"):
#   Soil_Moisture  the soil probe's calibrated reading as a fraction, 0..1, the scale of the training data
#   Slope_Angle    the node's inclination from the BNO055, in degrees: the node's box rides on the soil surface
#   Rainfall       rainfall in mm since the run started. The node has no rain gauge yet, so live readings have none
INPUTS = {
    "Soil_Moisture": ("soil_moisture_pct", 0.01),
    "Slope_Angle": ("slope_angle_deg", 1.0),
    "Rainfall": ("rainfall_mm", 1.0),
}


@dataclass(frozen=True)
class Explanation:
    base_value: float  # E[P(landslide)] over the background rows
    shap_values: dict[str, float]  # per input, in probability (0.05 = 5 percentage points)
    feature_values: dict[str, float | None]  # the inputs as the model saw them; None = missing

    @property
    def output_value(self) -> float:
        return self.base_value + sum(self.shap_values.values())

    def contribution_percent(self) -> dict[str, float]:
        """Signed share of the total |SHAP| (the ERD's contribution_percent). Absolute values sum to 100."""
        total = sum(abs(v) for v in self.shap_values.values())
        return {k: (100.0 * v / total if total else 0.0) for k, v in self.shap_values.items()}

    def contributions(self) -> list[dict]:
        percent = self.contribution_percent()
        return [
            {
                "sensor_name": k,
                "feature_value": self.feature_values.get(k),
                "shap_value": v,
                "contribution_percent": percent[k],
            }
            for k, v in self.shap_values.items()
        ]


class XGBoostModel:
    placeholder = False

    def __init__(self, directory: Path = DEFAULT_MODEL_DIR) -> None:
        self.metadata = json.loads((directory / "metadata.json").read_text(encoding="utf-8"))
        self.name: str = self.metadata["name"]
        self.features: tuple[str, ...] = tuple(self.metadata["features"])
        self.threshold = float(self.metadata["threshold"])
        unknown = [f for f in self.features if f not in INPUTS]
        if unknown:
            raise ValueError(f"the model needs {unknown}, which the dashboard does not compute: add them to INPUTS")
        if not 0.0 < self.threshold < 1.0:
            raise ValueError(f"alarm threshold {self.threshold} is not between 0 and 1")

        self.booster = xgb.Booster()
        self.booster.load_model(directory / "xgboost.json")
        objective = json.loads(self.booster.save_config())["learner"]["objective"]["name"]
        if objective != "binary:logistic":
            raise ValueError(f"expected a binary:logistic model, found {objective}")
        if list(self.booster.feature_names or self.features) != list(self.features):
            raise ValueError(f"the trees expect {self.booster.feature_names}, the metadata says {self.features}")

        background_file = directory / self.metadata["background"]["file"]
        with open(background_file, encoding="utf-8") as f:
            header = f.readline().strip().split(",")
        if header != list(self.features):
            raise ValueError(f"{background_file.name} has columns {header}, expected {list(self.features)}")
        self.background = np.loadtxt(background_file, delimiter=",", skiprows=1, ndmin=2)

        m = len(self.features)
        # Every coalition except the empty and the full one; those two are the base value and the prediction.
        self._coalitions = [s for k in range(1, m) for s in itertools.combinations(range(m), k)]
        self._weights = [math.factorial(k) * math.factorial(m - k - 1) / math.factorial(m) for k in range(m)]
        self.base_value = float(self._probability(self.background).mean(dtype=np.float64))

        source = self.metadata.get("source", {})
        dataset = Path(source.get("dataset_file", "its training dataset")).name
        self.description = (
            f"XGBoost from the {source.get('branch', '?')} branch (commit {source.get('commit', '?')}), trained on "
            f"{dataset}. It has not been tested on flume data yet."
        )

    def _probability(self, rows: np.ndarray) -> np.ndarray:
        return self.booster.inplace_predict(rows)

    def _row(self, inputs: Values) -> np.ndarray:
        return np.array([math.nan if inputs.get(f) is None else float(inputs[f]) for f in self.features])

    def inputs(self, measures: Values) -> dict[str, float | None]:
        """The model's inputs for one reading, in the model's order. None where the measure is missing."""
        out = {}
        for f in self.features:
            key, factor = INPUTS[f]
            value = measures.get(key)
            out[f] = None if value is None else value * factor
        return out

    def predict_proba(self, inputs: Values) -> float:
        return float(self._probability(self._row(inputs)[None, :])[0])

    def explain(self, inputs: Values) -> Explanation:
        x = self._row(inputs)
        m = len(self.features)
        everything = tuple(range(m))
        value = {(): self.base_value, everything: float(self._probability(x[None, :])[0])}
        if self._coalitions:
            # v(S): the mean prediction with the inputs in S taken from this reading and the rest from each
            # background row. All coalitions go to the model in one call.
            blocks = []
            for s in self._coalitions:
                rows = self.background.copy()
                rows[:, s] = x[list(s)]
                blocks.append(rows)
            means = self._probability(np.vstack(blocks)).reshape(len(blocks), -1).mean(axis=1, dtype=np.float64)
            value.update(zip(self._coalitions, means.tolist()))
        shap_values = {}
        for i, name in enumerate(self.features):
            shap_values[name] = sum(
                self._weights[len(s)] * (value[tuple(sorted(s + (i,)))] - v) for s, v in value.items() if i not in s
            )
        return Explanation(self.base_value, shap_values, {f: inputs.get(f) for f in self.features})

    def public(self) -> dict:
        """What the pages need to know about the model."""
        return {
            "name": self.name,
            "placeholder": self.placeholder,
            "description": self.description,
            "threshold": self.threshold,
            "base_value": self.base_value,
            "inputs": [{"feature": f, "measure": INPUTS[f][0]} for f in self.features],
        }


def load_model(directory: Path | None = None) -> XGBoostModel:
    """The model the dashboard serves: the export in model/ unless GEOSENTRY_MODEL_DIR points elsewhere."""
    return XGBoostModel(directory or DEFAULT_MODEL_DIR)
