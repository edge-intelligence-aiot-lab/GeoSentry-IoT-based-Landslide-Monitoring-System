"""Landslide risk model and its SHAP explanation.

The pipeline and the dashboard depend on this contract only:

    model.predict_proba(features) -> P(landslide), 0..1
    model.explain(features)       -> Explanation (SHAP values in log-odds; base_value + sum == output_value)

The thesis model is XGBoost explained with shap.TreeExplainer (manuscript 3.3.3.3, milestones M4/M5). Until it
is trained, PlaceholderModel stands in for it: a logistic model with hand-set weights. It has not been fitted
to any data, so its probabilities say nothing about real slopes. It exists so the dashboard and the
conditional-XAI flow can be built and demonstrated now. Its SHAP values are exact: for a linear model with
independent features, the interventional SHAP value of feature i is w_i * (x_i - E[x_i]).
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass

from .telemetry import FEATURES

Features = Mapping[str, float | None]


def sigmoid(z: float) -> float:
    if z >= 0:
        return 1.0 / (1.0 + math.exp(-z))
    ez = math.exp(z)
    return ez / (1.0 + ez)


@dataclass(frozen=True)
class Explanation:
    base_value: float  # E[f(x)] over the background data, log-odds
    shap_values: dict[str, float]  # per feature, log-odds
    feature_values: dict[str, float | None]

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


class PlaceholderModel:
    name = "placeholder-logistic-v0"
    placeholder = True
    description = "Hand-set logistic stand-in until the XGBoost model is trained (M4). It is not fitted to any data."

    WEIGHTS = {  # log-odds per unit of each feature
        "soil_moisture_pct": 0.045,
        "rain_intensity_pct": 0.012,
        "tilt_change_deg": 0.55,
        "vibration_count": 0.12,
    }
    BACKGROUND = {  # E[x]: a dry, still bed
        "soil_moisture_pct": 30.0,
        "rain_intensity_pct": 0.0,
        "tilt_change_deg": 0.2,
        "vibration_count": 0.0,
    }
    BASE_VALUE = -4.4  # f(E[x]): about 1.2 % risk

    def _terms(self, features: Features) -> dict[str, float]:
        """w_i * (x_i - E[x_i]) per feature; for a linear model these are also the exact SHAP values.

        A missing input (an IMU fault) carries no information, so it takes its background value and adds 0.
        """
        terms = {}
        for k in FEATURES:
            x = features.get(k)
            terms[k] = 0.0 if x is None else self.WEIGHTS[k] * (x - self.BACKGROUND[k])
        return terms

    def predict_proba(self, features: Features) -> float:
        return sigmoid(self.BASE_VALUE + sum(self._terms(features).values()))

    def explain(self, features: Features) -> Explanation:
        return Explanation(self.BASE_VALUE, self._terms(features), {k: features.get(k) for k in FEATURES})


def load_model() -> PlaceholderModel:
    """The model the dashboard serves. Load the trained XGBoost model here once M4/M5 are done."""
    return PlaceholderModel()
