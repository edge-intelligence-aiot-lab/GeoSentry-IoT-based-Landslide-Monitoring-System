# GeoSentry

IoT-Based Landslide Monitoring and Early Warning System
Using Explainable Artificial Intelligence (XAI).

## Project Components

- Hardware: ESP32, sensors, and LoRaWAN gateway
- Dashboard: Flask, HTML, CSS, and JavaScript
- Machine Learning: XGBoost and SHAP

## Development Status

Under development.

## Machine Learning and XAI

The models are trained on `Model/Modified_landslide_dataset_1.csv` with three inputs: `Soil_Moisture` (0-1),
`Slope_Angle` (degrees) and `Rainfall` (mm). XGBoost was selected from the three candidates.

| Folder | Contents |
|---|---|
| `Model/xgboost` | Selected model: training script, `xgboost.joblib`, `xgboost_metadata.json` (alarm threshold, settings, scores), figures |
| `Model/LightGBM`, `Model/RandomForest` | The two compared models, same layout |
| `Explainable_AI` | `SHAP_xai.py` (explanations for the XGBoost model) and `LIME_xai.py` (for comparison) |

### Setup

```
pip install -r Model/requirements.txt
```

The versions are pinned because the saved `.joblib` models must be loaded with the same library versions.

### Run

The scripts work from any folder:

```
python Model/xgboost/xgboost_training.py    # retrains; overwrites the model, metadata and figures in Model/xgboost
python Explainable_AI/SHAP_xai.py           # SHAP figures in Explainable_AI/results/shap
```

A training script pauses at each chart until its window is closed.

### Use the saved model

```python
import json
import joblib
import pandas as pd

model = joblib.load("Model/xgboost/xgboost.joblib")
threshold = json.load(open("Model/xgboost/xgboost_metadata.json"))["threshold"]  # 0.12
reading = pd.DataFrame([[0.85, 45, 240]], columns=["Soil_Moisture", "Slope_Angle", "Rainfall"])
alert = model.predict_proba(reading)[0, 1] >= threshold  # not model.predict(), which uses 0.5
```

For a plain-language explanation of one reading, run from inside `Explainable_AI`:
`from SHAP_xai import explain_reading` and then `explain_reading(0.85, 45, 240)`. Pass `None` for a sensor that is
not reporting.

### Not done yet

- The model's inputs do not match what the sensor node sends (soil moisture %, raindrop %, tilt change, vibration).
  The model is not connected to the dashboard.
- The sensor-noise values in the training scripts (`SENSOR_SIGMA`) are placeholders until the calibration test
  (manuscript 3.5.1).