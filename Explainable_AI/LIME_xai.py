"""LIME explanations for the selected landslide model (Model/xgboost/xgboost.joblib).

Setup: pip install lime
Run:   python LIME_xai.py                  -> figures in results/lime/
Use:   from LIME_xai import explain_reading
       explain_reading(soil_moisture=0.85, slope_angle=45, rainfall=240)

Uses LIME's library defaults (quartile bins, default kernel width). A tuned setting was also tested in
compare_shap_lime.py but was not better on the test readings.

A MISSING READING IS REFUSED ON PURPOSE. LIME bins a missing value as if it were the highest one, so for
a dead moisture sensor it reports "Soil_Moisture > 0.80", a reading that never happened.
"""
import json
from pathlib import Path

import joblib
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from lime.lime_tabular import LimeTabularExplainer
from sklearn.model_selection import train_test_split

HERE = Path(__file__).resolve().parent
MODEL_DIR = HERE.parent / "Model"
OUTPUT_DIR = HERE / "results" / "lime"
SEED, NUM_SAMPLES = 42, 5000

MODEL = joblib.load(MODEL_DIR / "xgboost" / "xgboost.joblib")
METADATA = json.loads((MODEL_DIR / "xgboost" / "xgboost_metadata.json").read_text(encoding="utf-8"))
FEATURES, THRESHOLD = METADATA["features"], METADATA["threshold"]

# Same 80/20 split as the training scripts: LIME's reference data are training rows only.
_df = pd.read_csv(MODEL_DIR / "Modified_landslide_dataset_1.csv")
X_train, X_test, _, _ = train_test_split(_df[FEATURES].astype(float), _df["Landslide"], test_size=0.2,
                                         stratify=_df["Landslide"], random_state=42)


def predict_proba(rows):
    return MODEL.predict_proba(pd.DataFrame(np.atleast_2d(rows), columns=FEATURES))


def lime_explanation(row):
    # A new, seeded explainer per reading: the same reading always gives the same explanation.
    # This hides LIME's sampling variation, it does not remove it (see compare_shap_lime.py).
    explainer = LimeTabularExplainer(X_train.to_numpy(), feature_names=FEATURES, class_names=["No Landslide", "Landslide"],
                                     mode="classification", random_state=SEED)
    return explainer.explain_instance(row, predict_proba, labels=(1,), num_features=len(FEATURES), num_samples=NUM_SAMPLES)


def explain_reading(soil_moisture, slope_angle, rainfall):
    """Explain one complete reading. Raises ValueError if any sensor is not reporting."""
    row = np.array([np.nan if v is None else float(v) for v in (soil_moisture, slope_angle, rainfall)])
    if np.isnan(row).any():
        raise ValueError("LIME cannot explain a reading with a missing sensor: it would invent a value. Use SHAP_xai instead.")
    explanation = lime_explanation(row)
    score = float(predict_proba(row)[0, 1])
    factors = [dict(feature=FEATURES[j], value=float(row[j]), weight=float(weight), rule=rule)
               for (j, weight), (rule, _) in zip(explanation.as_map()[1], explanation.as_list(label=1))]
    return dict(score=score, alert=score >= THRESHOLD, threshold=THRESHOLD, factors=factors,
                local_r2=float(explanation.score), local_model_score=float(explanation.local_pred[0]))


def main():
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    examples = {"high_risk": (0.85, 45, 240), "low_risk": (0.20, 12, 90), "mixed_signals": (0.62, 21, 219)}
    for name, values in examples.items():
        result = explain_reading(*values)
        print(f"\n{name}: score {result['score'] * 100:.0f}% -> {'ALERT' if result['alert'] else 'no alert'} "
              f"(LIME's local model says {result['local_model_score'] * 100:.0f}%, local R2 {result['local_r2']:.2f})")
        for factor in result["factors"]:
            print(f"  - {factor['rule']}: {'raises' if factor['weight'] > 0 else 'lowers'} risk (weight {factor['weight']:+.3f})")
        lime_explanation(np.array(values, dtype=float)).as_pyplot_figure(label=1)
        plt.savefig(OUTPUT_DIR / f"lime_bar_{name}.png", dpi=200, bbox_inches="tight")
        plt.close("all")

    # LIME has no native global view. This averages local weights over held-out rows, for comparison only.
    weights = np.zeros((100, len(FEATURES)))
    for i, row in enumerate(X_test.to_numpy()[:100]):
        for j, weight in lime_explanation(row).as_map()[1]:
            weights[i, j] = weight
    importance = pd.Series(np.abs(weights).mean(0), index=FEATURES).sort_values(ascending=False)
    importance.rename("mean_abs_lime_weight").to_csv(OUTPUT_DIR / "lime_global_importance.csv", index_label="feature")
    print("\nMean |LIME weight| on 100 held-out rows:", importance.round(4).to_dict())
    print(f"Figures saved to {OUTPUT_DIR}")


if __name__ == "__main__":
    main()
