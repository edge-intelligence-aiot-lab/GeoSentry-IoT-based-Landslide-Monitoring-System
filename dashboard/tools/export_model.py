"""Copy the team's trained XGBoost model into the dashboard, in a form the Pi can load safely.

The training script on the Model_Training branch saves a joblib file. joblib files are pickles: loading one can
run code, and it needs the exact library versions it was saved with. So the dashboard never loads it. This tool
loads it once, on a PC, and writes three files to dashboard/model/:

  xgboost.json     the same trees in XGBoost's own JSON format (no pickle, loads in any XGBoost 3.x)
  metadata.json    the inputs, the alarm threshold and where the model came from
  background.csv   the training rows: the background data for SHAP, the same rows Explainable_AI/SHAP_xai.py uses

Then it checks that the JSON model gives exactly the joblib's probabilities, with and without missing values.

Needs the packages in the Model_Training branch's Model/requirements.txt (joblib, pandas, scikit-learn and
XGBoost; xgboost-cpu works too). From the dashboard folder:

  python tools/export_model.py <checkout of the Model_Training branch> [--commit <hash>]

Only run it on the team's own model files: it unpickles the joblib.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import itertools
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import xgboost as xgb
from sklearn.model_selection import train_test_split

DASHBOARD_DIR = Path(__file__).resolve().parent.parent
# Paths inside the Model_Training branch.
MODEL_FILE = Path("Model/xgboost/xgboost.joblib")
METADATA_FILE = Path("Model/xgboost/xgboost_metadata.json")
DATASET_FILE = Path("Model/Modified_landslide_dataset_1.csv")
LABEL = "Landslide"


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def commit_of(checkout: Path) -> str | None:
    try:
        out = subprocess.run(["git", "-C", str(checkout), "rev-parse", "--short", "HEAD"], capture_output=True, text=True)
    except OSError:
        return None
    return out.stdout.strip() if out.returncode == 0 else None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("checkout", type=Path, help="folder with a checkout of the Model_Training branch")
    parser.add_argument("--commit", help="the branch commit the files come from (default: asked from git)")
    parser.add_argument("--out", type=Path, default=DASHBOARD_DIR / "model", help="default: dashboard/model")
    args = parser.parse_args()

    root = args.checkout.resolve()
    commit = args.commit or commit_of(root)
    if not commit:
        parser.error("not a git checkout: say which commit the files come from with --commit")
    meta = json.loads((root / METADATA_FILE).read_text(encoding="utf-8"))
    features = list(meta["features"])
    threshold = float(meta["threshold"])

    clf = joblib.load(root / MODEL_FILE)
    booster = clf.get_booster()
    if list(booster.feature_names or []) != features:
        sys.exit(f"the model's inputs {booster.feature_names} differ from its metadata {features}")
    objective = json.loads(booster.save_config())["learner"]["objective"]["name"]
    if objective != "binary:logistic":
        sys.exit(f"expected a binary:logistic model, found {objective}")

    # The background: the training part of the scripts' 80/20 split, exactly as Explainable_AI/SHAP_xai.py makes it.
    df = pd.read_csv(root / DATASET_FILE)
    x_train, _, _, _ = train_test_split(
        df[features].astype(float), df[LABEL], test_size=0.2, stratify=df[LABEL], random_state=42
    )

    out = args.out
    out.mkdir(parents=True, exist_ok=True)
    staged = out / "xgboost.new.json"  # the .json ending makes XGBoost write JSON
    booster.save_model(staged)

    # Check: the JSON model must reproduce the joblib's probabilities exactly, also with missing inputs (NaN).
    exported = xgb.Booster()
    exported.load_model(staged)
    data = df[features].astype(float).to_numpy()
    gappy = data.copy()
    gappy[np.random.default_rng(0).random(data.shape) < 0.3] = np.nan
    lows, highs = data.min(axis=0), data.max(axis=0)
    axes = [np.append(np.linspace(lo - 0.2 * (hi - lo), hi + 0.2 * (hi - lo), 15), np.nan) for lo, hi in zip(lows, highs)]
    grid = np.array(list(itertools.product(*axes)))
    worst = 0.0
    rows = 0
    for block in (data, gappy, grid):
        joblib_p = clf.predict_proba(pd.DataFrame(block, columns=features))[:, 1]
        worst = max(worst, float(np.abs(exported.inplace_predict(block) - joblib_p).max()))
        rows += len(block)
    if worst > 1e-7:
        staged.unlink()
        sys.exit(f"the JSON model differs from the joblib by up to {worst:.2e}; model/ was left as it was")

    staged.replace(out / "xgboost.json")
    with open(out / "background.csv", "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(features)
        writer.writerows([repr(float(v)) for v in row] for row in x_train.to_numpy())

    info = {
        "name": f"xgboost-{commit[:7]}",
        "model": meta.get("model", "XGBoost"),
        "features": features,
        "threshold": threshold,
        "source": {
            "branch": "Model_Training",
            "commit": commit,
            "model_file": MODEL_FILE.as_posix(),
            "model_sha256": sha256(root / MODEL_FILE),
            "dataset_file": DATASET_FILE.as_posix(),
            "dataset_sha256": sha256(root / DATASET_FILE),
        },
        "background": {
            "file": "background.csv",
            "rows": len(x_train),
            "how": "training part of train_test_split(test_size=0.2, stratify=Landslide, random_state=42)",
        },
        "exported": {
            "at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
            "xgboost": xgb.__version__,
            "check": f"same probabilities as the joblib on {rows} rows, some with missing inputs (max difference {worst:.1e})",
        },
    }
    (out / "metadata.json").write_text(json.dumps(info, indent=2) + "\n", encoding="utf-8")
    print(f"{info['name']}: inputs {', '.join(features)}, alarm threshold {threshold}")
    print(f"wrote {', '.join(p.name for p in (out / 'xgboost.json', out / 'metadata.json', out / 'background.csv'))} to {out}")
    print(info["exported"]["check"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
