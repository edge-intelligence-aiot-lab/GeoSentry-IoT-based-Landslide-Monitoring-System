"""SHAP explanations for the selected landslide model (Model/xgboost/xgboost.joblib).

Run:   python SHAP_xai.py                  -> figures in results/shap/
Use:   from SHAP_xai import explain_reading
       explain_reading(soil_moisture=0.85, slope_angle=45, rainfall=240)
       explain_reading(soil_moisture=None, slope_angle=45, rainfall=240)   # sensor not reporting

Uses the SHAP library's EXACT algorithm on the landslide probability. TreeExplainer with
model_output="probability" is not used: its values add up to the prediction, but the split between
factors is only approximate (it differed from the true Shapley values by up to 0.10 on this model).
"""
import json
from pathlib import Path

import joblib
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import shap
from sklearn.model_selection import train_test_split

HERE = Path(__file__).resolve().parent
MODEL_DIR = HERE.parent / "Model"
OUTPUT_DIR = HERE / "results" / "shap"

MODEL = joblib.load(MODEL_DIR / "xgboost" / "xgboost.joblib")
METADATA = json.loads((MODEL_DIR / "xgboost" / "xgboost_metadata.json").read_text(encoding="utf-8"))
FEATURES, THRESHOLD = METADATA["features"], METADATA["threshold"]
NAMES = {"Soil_Moisture": "Soil moisture", "Slope_Angle": "Slope angle", "Rainfall": "Rainfall"}
FORMATS = {"Soil_Moisture": "{:.2f}", "Slope_Angle": "{:.0f} degrees", "Rainfall": "{:.0f} mm"}

# Same 80/20 split as the training scripts: background from training rows, figures from held-out rows.
_df = pd.read_csv(MODEL_DIR / "Modified_landslide_dataset_1.csv")
X_train, X_test, _, _ = train_test_split(_df[FEATURES].astype(float), _df["Landslide"], test_size=0.2,
                                         stratify=_df["Landslide"], random_state=42)
# All training rows are the background. A 100-row sample is faster but unstable: the main factor changed
# in 55% of borderline readings depending on which rows were drawn (0% with all rows).
BACKGROUND = X_train.to_numpy()


def probability(rows):
    return MODEL.predict_proba(pd.DataFrame(np.atleast_2d(rows), columns=FEATURES))[:, 1]


EXPLAINER = shap.explainers.Exact(probability, shap.maskers.Independent(BACKGROUND, max_samples=len(BACKGROUND)),
                                  feature_names=[NAMES[f] for f in FEATURES])


def explain_reading(soil_moisture, slope_angle, rainfall):
    """Explain one reading. Pass None for a sensor that is not reporting."""
    row = np.array([np.nan if v is None else float(v) for v in (soil_moisture, slope_angle, rainfall)])
    if np.isnan(row).all():
        raise ValueError("No sensor is reporting: there is nothing to explain.")
    explanation = EXPLAINER(row[None, :], silent=True)[0]
    score = float(probability(row)[0])
    factors = []
    for j in np.argsort(-np.abs(explanation.values)):
        missing = bool(np.isnan(row[j]))
        points = float(explanation.values[j] * 100)
        reading = "no reading (sensor not reporting)" if missing else FORMATS[FEATURES[j]].format(row[j])
        effect = "little or no effect" if abs(points) < 0.5 else f"{'raises' if points > 0 else 'lowers'} the score by {abs(points):.0f} points"
        factors.append(dict(feature=FEATURES[j], missing=missing, value=None if missing else float(row[j]), points=points,
                            text=f"{NAMES[FEATURES[j]]}: {reading} - {effect}"))
    return dict(score=score, alert=score >= THRESHOLD, threshold=THRESHOLD,
                base_score=float(explanation.base_values), factors=factors)


def main():
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    global_explanation = EXPLAINER(X_test.to_numpy(), silent=True)
    error = np.abs(global_explanation.base_values + global_explanation.values.sum(1) - probability(X_test.to_numpy()))
    print(f"Largest gap between the model score and base + SHAP values: {error.max():.1e}")
    importance = pd.Series(np.abs(global_explanation.values).mean(0), index=FEATURES).sort_values(ascending=False)
    importance.rename("mean_abs_shap").to_csv(OUTPUT_DIR / "shap_global_importance.csv", index_label="feature")
    print("Mean |SHAP| on the held-out rows:", importance.round(4).to_dict())

    for name, plot in (("shap_global_bar", shap.plots.bar), ("shap_beeswarm", shap.plots.beeswarm)):
        plt.figure()
        plot(global_explanation, show=False)
        plt.savefig(OUTPUT_DIR / f"{name}.png", dpi=200, bbox_inches="tight")
        plt.close("all")

    examples = {"high_risk": (0.85, 45, 240), "low_risk": (0.20, 12, 90), "mixed_signals": (0.62, 21, 219),
                "moisture_sensor_dead": (None, 45, 240)}
    for name, values in examples.items():
        result = explain_reading(*values)
        print(f"\n{name}: score {result['score'] * 100:.0f}% -> {'ALERT' if result['alert'] else 'no alert'}")
        for factor in result["factors"]:
            print("  -", factor["text"])
        row = np.array([np.nan if v is None else float(v) for v in values])
        plt.figure()
        shap.plots.waterfall(EXPLAINER(row[None, :], silent=True)[0], show=False)
        plt.savefig(OUTPUT_DIR / f"shap_waterfall_{name}.png", dpi=200, bbox_inches="tight")
        plt.close("all")
    print(f"\nFigures saved to {OUTPUT_DIR}")


if __name__ == "__main__":
    main()
