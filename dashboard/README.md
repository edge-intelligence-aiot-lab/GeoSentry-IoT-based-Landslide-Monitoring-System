# GeoSentry dashboard

The Flask dashboard from manuscript sections 3.2.3 and 3.3.4 and Table 3.6.

- **Live** (dual pane)
  - *01 Real-time telemetry*: a colour-coded risk banner with the landslide probability on a Normal / Watch /
    Warning scale and the main SHAP driver of an alert, gauges for soil moisture, rainfall intensity, tilt change
    and vibration (each with the node's own threshold), and the last 10 minutes as time series.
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

Open http://127.0.0.1:5000 and stop the server with Ctrl+C. One simulated flume run takes 260 s. To speed it up for
a demo, in PowerShell:

```
$env:GEOSENTRY_SIM_SPEED = "4"; .venv\Scripts\python app.py
```

## Run it on the Pi

The Pi (`thesis@192.168.137.22`, on the PC's hotspot) runs the dashboard as the `geosentry-dashboard` systemd
service from `~/geosentry-dashboard`, serving http://192.168.137.22:5000 to any device on the same network. To
update or reinstall it, from this folder on the PC (Git Bash):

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

After an update: `sudo systemctl restart geosentry-dashboard`. Logs: `journalctl -u geosentry-dashboard -f`.

## What is real and what is a stand-in

| Part | Now | Replaced by |
|---|---|---|
| Data | Synthetic flume run (`geosentry/simulator.py`). Every row is stored with `source = 'simulated'` and the pages show a "Simulated data" stamp. | ChirpStack MQTT uplinks from the Pi (M2) |
| Model | Hand-set logistic placeholder (`geosentry/model.py`), not trained on any data. Its SHAP values are exact for itself. | XGBoost with `shap.TreeExplainer` (M4/M5) |
| Calibration | Uncalibrated ADC end points (`geosentry/config.py`) | The section 3.5.1 calibration |

Do not report numbers or screenshots from this version as results. The two stamps stay in the title block until
the real data source and model are connected.

## Settings

All optional, as environment variables:

| Variable | Default | Meaning |
|---|---|---|
| `GEOSENTRY_HOST` | `127.0.0.1` | `0.0.0.0` serves other devices on the LAN (use it on the Pi) |
| `GEOSENTRY_PORT` | `5000` | |
| `GEOSENTRY_WARN_THRESHOLD` | `0.50` | Probability for WARNING: SHAP runs and an alert is logged |
| `GEOSENTRY_WATCH_THRESHOLD` | `0.30` | Probability for WATCH |
| `GEOSENTRY_DB` | `data/geosentry-sim.db` | SQLite file |
| `GEOSENTRY_SIM_INTERVAL` | `2.0` | Seconds between simulated readings |
| `GEOSENTRY_SIM_SPEED` | `1.0` | Simulated seconds per real second |

The node's buzzer thresholds (`EdgeThresholds` in `config.py`) are copied from `firmware/node/config.h`. Keep the
two in sync.

## Code

```
app.py               entry point
geosentry/
  config.py          settings, sensor calibration, node thresholds
  telemetry.py       reading record, input validation (mirrors the firmware's gsValid), features
  model.py           risk-model contract and the placeholder model with exact SHAP
  pipeline.py        validate -> features -> inference -> conditional SHAP -> store -> push to browsers
  store.py           SQLite in the four ERD tables (Figure 3.6)
  simulator.py       synthetic flume run
  web.py             Flask pages and JSON / SSE endpoints
templates/, static/  pages, CSS and JavaScript; static/fonts holds the bundled fonts
tools/
  make_contours.py   draws the title block's contour lines (static/img/contours.svg)
tests/               pytest suite
```

## API

| Endpoint | Returns |
|---|---|
| `GET /api/health` | Status, data source, model, row count |
| `GET /api/state?minutes=10` | Settings, latest reading, recent series, last SHAP explanation, SHAP summary |
| `GET /api/stream` | Server-Sent Events: one `reading` event per processed reading |
| `GET /api/history?status=all&limit=50&offset=0` | One ledger page. `status` is `all`, `elevated`, `warning` or `alerts` |
| `GET /api/history.csv?status=all` | The whole ledger as CSV |

## Database

SQLite with the four ERD tables: `sensor_telemetry`, `ml_inference`, `shap_contributions` and `system_alerts`.
The ERD columns are kept as drawn. The extra columns are marked `added` in `geosentry/store.py`: node id, frame
counter, LoRa RSSI/SNR, the model inputs, model name, SHAP base value, processing time and the signed SHAP value.
Update Figure 3.6 if you keep them.

## Tests

```
.venv\Scripts\python -m pip install -r requirements-dev.txt
.venv\Scripts\python -m pytest
```

## Next steps

1. MQTT source: subscribe to ChirpStack's `application/+/device/+/event/up` on the Pi, decode each uplink into a
   `Reading` with `source = 'lorawan'`, and pass it to `pipeline.process`.
2. Train XGBoost (M4) and load it with `shap.TreeExplainer` in `load_model()`.
3. ~~Run on the Pi as a systemd service.~~ Done 2026-12-09, see "Run it on the Pi".
