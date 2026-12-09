# GeoSentry dashboard

The Flask dashboard from manuscript sections 3.2.3 and 3.3.4 and Table 3.6.

- **Live** (dual pane)
  - *01 Real-time telemetry*: a colour-coded risk banner with the landslide probability on a Normal / Watch /
    Warning scale, the model's inputs for the reading and the main SHAP driver of an alert, gauges for soil
    moisture, rainfall intensity, tilt change and vibration (each with the node's own threshold), and the last
    10 minutes as time series.
  - *02 Explainability layer*: a force plot and signed contribution bars for the latest alert, plus a mean
    |SHAP| summary. SHAP runs only when the probability reaches the warning threshold (conditional XAI, 3.3.2.1).
- **History** (*03 Historical telemetry*): the ledger of every stored reading and prediction, with filters and a
  CSV export for post-simulation audits.

The pages update without a refresh (Server-Sent Events). Nothing loads from a CDN, so the dashboard also works
on a network without internet access.

## Design

A field sheet: warm paper and ink, like a survey sheet or an instrument log. The section names and numbers follow
Table 3.6, so screenshots match the manuscript.

- Colour is kept for meaning. Traces and gauges are drawn in ink. The status colours (Normal, Watch, Warning)
  always come with an icon and a label. The SHAP pair (vermilion raises the risk, blue lowers it) was checked for
  colour-blind separation and contrast in both themes. A dashed line always means a threshold.
- Light and dark themes: the **Light | Dark** switch at the right of the title block, with the words written on it so
  nobody has to guess what an icon means. Light is the default for everyone, whatever the computer's own setting:
  dark text on a light background gave better visual acuity and proofreading in both younger and older adults
  (Piepenbrock, Mayr, Mund & Buchner, 2013, *Ergonomics* 56(7), doi:10.1080/00140139.2013.790485). Dark is for a dim
  room, such as overnight monitoring. The browser remembers the choice, and every open GeoSentry tab follows it.
- The fonts are bundled in `static/fonts`: Barlow, Barlow Semi Condensed and IBM Plex Mono, all under the SIL Open
  Font License (the licence texts are next to them). The page looks the same offline on the Pi.
- The contour lines in the title block show a hillside with a landslide scar and its scarp symbol. They are drawn
  by `tools/make_contours.py`; run `python tools/make_contours.py` to redraw `static/img/contours.svg`.

## Run it (Windows)

```
cd dashboard
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python app.py
```

Open http://127.0.0.1:5000 and stop the server with Ctrl+C. On the PC it shows the simulated flume run, since the
node's live data only reaches the Pi. One simulated run takes 260 s. To speed it up for a demo, in PowerShell:

```
$env:GEOSENTRY_SIM_SPEED = "4"; .venv\Scripts\python app.py
```

## Run it on the Pi

The Pi (`thesis@192.168.137.22`, on the PC's hotspot) runs the dashboard as the `geosentry-dashboard` systemd
service from `~/geosentry-dashboard`, serving http://192.168.137.22:5000 to any device on the same network.

There it shows the node's live data (`GEOSENTRY_SOURCE=lorawan` in `deploy/geosentry-dashboard.service`):

- ChirpStack decodes each uplink from the T-Beam and publishes it on the Pi's own MQTT broker (Mosquitto).
- `geosentry/lorawan.py` subscribes to that broker and turns each uplink into a reading, about one every 15 s.
- The readings are stored in `data/geosentry-lorawan.db`, apart from any simulated rows.
- The live page shows each uplink's radio signal at the gateway (RSSI and SNR) next to the reading number.

If the dashboard starts before the broker, or the broker restarts, it reconnects by itself.

To update or reinstall the dashboard, run this from this folder on the PC (Git Bash):

```
tar --exclude=./data --exclude=./.venv --exclude=__pycache__ --exclude=./.pytest_cache -cf - . \
  | ssh thesis@192.168.137.22 'mkdir -p ~/geosentry-dashboard && tar -xf - -C ~/geosentry-dashboard'
```

First install only, on the Pi:

```
cd ~/geosentry-dashboard
python3 -m venv venv && venv/bin/pip install -r requirements.txt
sudo install -m 644 deploy/geosentry-dashboard.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now geosentry-dashboard
```

After an update, on the Pi:

- Always: `sudo systemctl restart geosentry-dashboard`.
- If `requirements.txt` changed: run `venv/bin/pip install -r requirements.txt` first.
- If the service file changed: run the `sudo install ...` and `daemon-reload` lines above first.

Logs: `journalctl -u geosentry-dashboard -f` prints one line per uplink, with the node, frame counter, signal and
risk. `curl -s http://127.0.0.1:5000/api/health` shows whether the MQTT link is up and how many uplinks arrived.

## What is real and what is a stand-in

| Part | Now | Replaced by |
|---|---|---|
| Data | On the Pi: the node's LoRaWAN uplinks (`geosentry/lorawan.py`), stored with `source = 'lorawan'`. On a PC: the synthetic flume run (`geosentry/simulator.py`), stored with `source = 'simulated'` and marked with a "Simulated data" stamp. | Done (M2, 2026-12-09) |
| Model | The team's XGBoost from the `Model_Training` branch, commit 30ce1d5 (see "Model" below), with SHAP computed as in its `Explainable_AI/SHAP_xai.py` | Done (M4/M5, 2026-12-09). Not yet tested on flume data |
| Model inputs | Computed from the node's readings by a mapping the team has not agreed yet (see "Model inputs") | The agreed mapping |
| Rainfall | None on the live feed: the node has no rain gauge. The simulator makes one up | The flow sensor of the hardware revision |
| Calibration | Uncalibrated ADC end points (`geosentry/config.py`) | The section 3.5.1 calibration |

Do not report numbers or screenshots from this version as results yet: the sensors are not calibrated, the live
feed has no rainfall, and the model has not been tested on flume data.

## Model

The dashboard serves the team's XGBoost model from the `Model_Training` branch (`Model/xgboost`).
`tools/export_model.py` copied it into `model/`:

| File | What |
|---|---|
| `model/xgboost.json` | The trees, in XGBoost's own JSON format. The branch's `xgboost.joblib` is a pickle, which can run code when loaded and needs the exact library versions it was saved with, so the dashboard never loads it |
| `model/metadata.json` | Inputs, alarm threshold, and the source commit and checksums of the model and dataset files |
| `model/background.csv` | The 1600 training rows: the SHAP background, the same rows `Explainable_AI/SHAP_xai.py` uses |

When the model is retrained, export it again on a PC that has the branch's `Model/requirements.txt` installed. The
tool first checks that the JSON model gives exactly the joblib's probabilities, with and without missing inputs,
and only then replaces the files. Then update the reference numbers in `tests/test_model.py` from `SHAP_xai.py`.

```
python tools/export_model.py <checkout of the Model_Training branch>
```

### Model inputs

The model was trained on `Soil_Moisture` (0–1), `Slope_Angle` (degrees) and `Rainfall` (mm), not on the node's raw
values. `INPUTS` in `geosentry/model.py` computes them from each reading. This mapping is a proposal for the team
to agree on:

| Model input | Computed from | Notes |
|---|---|---|
| `Soil_Moisture` | Soil moisture % ÷ 100 | Uses the uncalibrated ADC end points until the 3.5.1 calibration |
| `Slope_Angle` | The node's inclination from the BNO055: acos(cos roll × cos pitch) | Assumes the node lies flat in its box on the soil surface. Missing on an IMU fault |
| `Rainfall` | Rainfall on the bed since the run started, mm | Missing on the live feed: the node has no rain gauge. The FC-37 raindrop % is not an amount of rain |

A missing input goes to XGBoost as a missing value, which the model was trained to handle. For this model a
missing rainfall raises the risk a lot. At a 24° slope and soil moisture 0.70, the probability is 97 % with no
rainfall, 46 % with 100 mm and 99.9 % with 250 mm. Until the node can measure rainfall, the live risk runs high.

The slope angle also sets how the rest behaves. At 35° or more the model gives about 99 % from the slope alone,
and between 10° and 20° the slope makes no difference. Soil moisture matters between about 0.55 and 0.70. A
flume angle of about 25–30° leaves room for soil moisture and rainfall to change the result.

### Alert levels

- **Warning** (SHAP runs and an alert is logged): the model's alarm threshold from its metadata, 0.12. It was
  chosen on the model branch for recall, with at least 85 % precision. The model's `predict()` uses 0.5, so the
  dashboard compares the probability with the threshold itself.
- **Watch**: half of the warning level, 0.06. This is a dashboard choice, not part of the model.

`GEOSENTRY_WARN_THRESHOLD` and `GEOSENTRY_WATCH_THRESHOLD` override both.

### SHAP

SHAP is computed the way `Explainable_AI/SHAP_xai.py` computes it. These are exact Shapley values of the landslide
probability, with the 1600 training rows as the background (interventional SHAP). With three inputs that takes
eight coalitions, so `geosentry/model.py` computes them with numpy and does not need the shap library.

- The values add up from the base value (the average probability over the training rows, 50 %) to the reading's
  probability. They are in percentage points (pts).
- A missing input is explained as missing, not as zero.
- `tests/test_model.py` checks the values against `SHAP_xai.py` to within 0.000002.
- One explanation takes about 5–8 ms on a PC.

The manuscript names `shap.TreeExplainer`. The model branch chose the Exact explainer instead: its notes say
TreeExplainer's probability output was off from the true Shapley values by up to 0.10 on this model. Update the
manuscript text to match.

## Settings

All optional, as environment variables:

| Variable | Default | Meaning |
|---|---|---|
| `GEOSENTRY_SOURCE` | `sim` | `sim`: the simulated flume run. `lorawan`: the node's uplinks from ChirpStack (the Pi's service uses this) |
| `GEOSENTRY_HOST` | `127.0.0.1` | `0.0.0.0` serves other devices on the LAN (use it on the Pi) |
| `GEOSENTRY_PORT` | `5000` | |
| `GEOSENTRY_WARN_THRESHOLD` | the model's, `0.12` | Probability for WARNING: SHAP runs and an alert is logged |
| `GEOSENTRY_WATCH_THRESHOLD` | half the warning level | Probability for WATCH |
| `GEOSENTRY_MODEL_DIR` | `model` | Folder with the exported model (`tools/export_model.py`) |
| `GEOSENTRY_DB` | `data/geosentry-<source>.db` | SQLite file |
| `GEOSENTRY_SIM_INTERVAL` | `2.0` | Seconds between simulated readings |
| `GEOSENTRY_SIM_SPEED` | `1.0` | Simulated seconds per real second |
| `GEOSENTRY_MQTT_HOST` | `127.0.0.1` | ChirpStack's MQTT broker (Mosquitto on the Pi) |
| `GEOSENTRY_MQTT_PORT` | `1883` | |
| `GEOSENTRY_MQTT_TOPIC` | `application/+/device/+/event/up` | ChirpStack's uplink events, every application and device |
| `GEOSENTRY_MQTT_USERNAME`, `GEOSENTRY_MQTT_PASSWORD` | none | Only if the broker requires a login. The Pi's broker does not for local connections |
| `GEOSENTRY_UPLINK_INTERVAL` | `15.0` | Seconds between the node's uplinks. The live page uses it to notice a silent node |

Two settings are copied from `hardware/sensor-node/node/config.h` on the `feature/lorawan-gateway` branch, so keep
them in sync with that file:

- the node's buzzer thresholds (`EdgeThresholds` in `config.py`);
- the uplink interval (`UPLINK_INTERVAL_MS`).

## Code

```
app.py               entry point
geosentry/
  config.py          settings, sensor calibration, node thresholds
  telemetry.py       reading record, input validation (mirrors the firmware's gsValid), measures incl. slope angle
  model.py           the XGBoost model, its inputs (INPUTS) and exact SHAP
  pipeline.py        validate -> measures -> model inputs -> inference -> conditional SHAP -> store -> push to browsers
  store.py           SQLite in the four ERD tables (Figure 3.6)
  simulator.py       synthetic flume run
  lorawan.py         live data: ChirpStack uplink events from MQTT -> readings
  web.py             Flask pages and JSON / SSE endpoints
model/               the exported XGBoost model, its metadata and the SHAP background rows
templates/, static/  pages, CSS and JavaScript; static/fonts holds the bundled fonts
tools/
  export_model.py    copies the Model_Training branch's model into model/ (run on a PC)
  make_contours.py   draws the title block's contour lines (static/img/contours.svg)
tests/               pytest suite
```

## API

| Endpoint | Returns |
|---|---|
| `GET /api/health` | Status, data source, model name, warning level, row count. For the live source, also the MQTT link: connected or not, uplinks received and skipped, time of the last one |
| `GET /api/state?minutes=10` | Settings, latest reading, recent series, last SHAP explanation, SHAP summary |
| `GET /api/stream` | Server-Sent Events: one `reading` event per processed reading |
| `GET /api/history?status=all&limit=50&offset=0` | One ledger page. `status` is `all`, `elevated`, `warning` or `alerts` |
| `GET /api/history.csv?status=all` | The whole ledger as CSV |

## Database

SQLite with the four ERD tables: `sensor_telemetry`, `ml_inference`, `shap_contributions` and `system_alerts`.
The ERD columns are kept as drawn. The extra columns are marked `added` in `geosentry/store.py`: node id, frame
counter, LoRa RSSI/SNR, the values computed from each reading (soil %, rain %, tilt change, slope angle, rainfall),
model name, SHAP base value, processing time and the signed SHAP value. Update Figure 3.6 if you keep them.

`slope_angle_deg` and `rainfall_mm` came with the XGBoost model. An older database gets them when the dashboard
starts, and its earlier rows hold NULL there. Rows from before the XGBoost model have `model_name`
`placeholder-logistic-v0`, and their SHAP values are in log-odds, not in probability. The pages only show SHAP
from the current model.

## Tests

```
.venv\Scripts\python -m pip install -r requirements-dev.txt
.venv\Scripts\python -m pytest
```

## Next steps

1. ~~MQTT source.~~ Done 2026-12-09: `geosentry/lorawan.py`, see "Run it on the Pi".
2. ~~Load the XGBoost model.~~ Done 2026-12-09, see "Model".
3. ~~Run on the Pi as a systemd service.~~ Done 2026-12-09, see "Run it on the Pi".
4. Put the section 3.5.1 calibration into `Calibration` in `config.py` once the sensors are wired to the node.
5. Decide how to keep the tilt baseline. Right now the dashboard takes the first reading with a working IMU after
   it starts and keeps it only in memory. If the dashboard restarts during a flume run, the baseline becomes the
   slope's already-tilted position, and later tilt changes read too small. Before the flume runs, either store the
   baseline in the database or have the node send its own. (The model's slope angle does not need a baseline.)
6. Agree on the model inputs with the model branch (see "Model inputs"), above all where the live rainfall comes
   from: the flow sensor on the node, or the pump setting entered for each run.
