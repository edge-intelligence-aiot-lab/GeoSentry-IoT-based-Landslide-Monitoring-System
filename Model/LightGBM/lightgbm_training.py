# Import Libraries
import json
import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
import seaborn as sns
import joblib

from pathlib import Path
from sklearn.model_selection import StratifiedKFold, train_test_split
from sklearn.metrics import (accuracy_score, recall_score, f1_score, precision_score, roc_auc_score,
                             confusion_matrix, classification_report, log_loss)
from lightgbm import LGBMClassifier

# Setups of PATHS
DATASET_PATH = Path("C:\\Users\\yanna\\OneDrive\\Documents\\School Activities\\Thesis\\GeoSentry-IoT-based-Landslide-Monitoring-System\\Model\\Modified_landslide_dataset_1.csv")
MODEL_PATH = Path("C:\\Users\\yanna\\OneDrive\\Documents\\School Activities\\Thesis\\GeoSentry-IoT-based-Landslide-Monitoring-System\\Model\\LightGBM\\lightgbm.joblib")
METADATA_PATH = MODEL_PATH.with_name("lightgbm_metadata.json")
CONFUSION_PATH = MODEL_PATH.with_name("lightgbm_confusion_matrix.png")
IMPORTANCE_PATH = MODEL_PATH.with_name("lightgbm_feature_importance.png")

SEED = 42
# False = use the tuned hyperparameters below. True = redo the random search (takes longer).
RUN_SEARCH = False

df = pd.read_csv(DATASET_PATH)

FEATURES = [
    'Soil_Moisture',
    'Slope_Angle',
    'Rainfall'
]
X = df[FEATURES].astype(float)
y = df['Landslide'].astype(int)

# Train_test_splitting the Dataset
X_train, X_test, y_train, y_test = train_test_split(X, y, test_size=0.2, stratify=y, random_state=42)
Xt, yt = X_train.to_numpy(), y_train.to_numpy()


# --- Simulated sensor problems ---
# ASSUMED 1-sigma sensor error. Replace with the MAE measured in manuscript 3.5.1, then rerun.
# Keep identical in the three training scripts and in Optimization/common.py.
SENSOR_SIGMA = {"Soil_Moisture": 0.04, "Slope_Angle": 1.5, "Rainfall_add": 3.0, "Rainfall_mul": 0.07}
BOUNDS = [(0.0, 1.0), (0.0, 90.0), (0.0, 400.0)]


def clip(a):
    for j, (low, high) in enumerate(BOUNDS):
        a[:, j] = np.clip(a[:, j], low, high)
    return a


def add_noise(data, rng, scale=1.0):
    a = np.array(data, dtype=float, copy=True)
    a[:, 0] += rng.normal(0, SENSOR_SIGMA["Soil_Moisture"] * scale, len(a))
    a[:, 1] += rng.normal(0, SENSOR_SIGMA["Slope_Angle"] * scale, len(a))
    a[:, 2] = (a[:, 2] * (1 + rng.normal(0, SENSOR_SIGMA["Rainfall_mul"] * scale, len(a)))
               + rng.normal(0, SENSOR_SIGMA["Rainfall_add"] * scale, len(a)))
    return clip(a)


def add_missing(data, rng, p):
    a = np.array(data, dtype=float, copy=True)
    mask = rng.random(a.shape) < p
    full = mask.all(axis=1)
    if full.any():
        mask[full, rng.integers(0, a.shape[1], full.sum())] = False
    a[mask] = np.nan
    return a


def add_outliers(data, rng, p):
    a = np.array(data, dtype=float, copy=True)
    for j, (low, high) in enumerate(BOUNDS):
        hit = rng.random(len(a)) < p
        a[hit, j] = rng.uniform(low, high, hit.sum())
    return a


def moisture_drift(data, rng, bias):
    a = np.array(data, dtype=float, copy=True)
    a[:, 0] += bias * rng.choice([-1.0, 1.0], len(a))
    return clip(a)


SCENARIOS = {
    "clean":       lambda d, r: np.array(d, dtype=float, copy=True),
    "combined":    lambda d, r: add_missing(add_outliers(add_noise(d, r), r, 0.03), r, 0.10),
    "missing_15":  lambda d, r: add_missing(d, r, 0.15),
    "moist_dead":  lambda d, r: np.column_stack([np.full(len(d), np.nan), np.asarray(d, dtype=float)[:, 1:]]),
    "moist_drift": lambda d, r: moisture_drift(d, r, 0.10),
    "noise_1x":    lambda d, r: add_noise(d, r, 1.0),
    "noise_3x":    lambda d, r: add_noise(d, r, 3.0),
    "outliers_5":  lambda d, r: add_outliers(d, r, 0.05),
}
TUNING_SCENARIOS = ["clean", "noise_1x", "missing_15", "combined"]


def corrupt(data, name, seed):
    # Same seed -> identical corrupted rows for every model (paired comparison)
    return SCENARIOS[name](np.asarray(data, dtype=float), np.random.default_rng([seed, list(SCENARIOS).index(name)]))


def augment(data, target, seed):
    # Training folds only: clean copy + 2 noisy copies + 1 noisy copy with random sensor dropout
    rng = np.random.default_rng([seed, 999])
    data, target = np.asarray(data, dtype=float), np.asarray(target)
    parts = [data, add_noise(data, rng), add_noise(data, rng), add_missing(add_noise(data, rng), rng, 0.20)]
    return pd.DataFrame(np.vstack(parts), columns=FEATURES), np.concatenate([target] * len(parts))


# Setup
def choose(rng, options):
    return options[int(rng.integers(len(options)))]


ORIGINAL_PARAMS = dict(n_estimators=200, learning_rate=0.05, num_leaves=15, max_depth=4, min_child_samples=5,
                       subsample=1.0, colsample_bytree=1.0, reg_lambda=0.0, reg_alpha=0.0)
TUNED_PARAMS = dict(n_estimators=300, learning_rate=0.07024532775075897, num_leaves=7, max_depth=6,
                    min_child_samples=20, subsample=0.7323214721992555, colsample_bytree=0.34,
                    reg_lambda=1.909831984808475, reg_alpha=0.1)


def build_model(params):
    # monotone_constraints: risk can never fall when moisture, slope or rainfall rises
    return LGBMClassifier(n_jobs=1, random_state=SEED, verbose=-1, subsample_freq=1,
                          monotone_constraints=[1, 1, 1], monotone_constraints_method='advanced', **params)


def sample_params(rng):
    return dict(n_estimators=int(choose(rng, [100, 200, 300, 400])),
                learning_rate=float(np.exp(rng.uniform(np.log(.02), np.log(.2)))),
                num_leaves=int(choose(rng, [4, 7, 15, 31])),
                max_depth=int(choose(rng, [2, 3, 4, 6])),
                min_child_samples=int(choose(rng, [5, 10, 20, 50])),
                subsample=float(rng.uniform(.6, 1)),
                colsample_bytree=float(choose(rng, [.34, .67, 1.0])),
                reg_lambda=float(np.exp(rng.uniform(np.log(.5), np.log(10)))),
                reg_alpha=float(choose(rng, [0, .1, .5, 1])))


def probability(fitted, data):
    return fitted.predict_proba(pd.DataFrame(data, columns=FEATURES))[:, 1]


def pick_threshold(actual, prob, min_precision=0.85):
    # Recall-weighted (F2) threshold, subject to the manuscript's 85% minimum precision
    best, best_f2 = 0.5, -1.0
    for t in np.linspace(0.05, 0.95, 181):
        pred = (prob >= t).astype(int)
        tp = int(((pred == 1) & (actual == 1)).sum())
        fp = int(((pred == 1) & (actual == 0)).sum())
        fn = int(((pred == 0) & (actual == 1)).sum())
        if tp == 0 or tp / (tp + fp) < min_precision:
            continue
        prec, rec = tp / (tp + fp), tp / (tp + fn)
        f2 = 5 * prec * rec / (4 * prec + rec)
        if f2 > best_f2 + 1e-12:
            best, best_f2 = round(float(t), 3), f2  # round: avoid 0.15999999999999998
    return best


def inner_cv(params):
    # 3-fold out-of-fold predictions under the four tuning conditions
    oof = {s: np.full(len(yt), np.nan) for s in TUNING_SCENARIOS}
    folds = StratifiedKFold(3, shuffle=True, random_state=SEED).split(Xt, yt)
    for k, (train_idx, val_idx) in enumerate(folds):
        fold_model = build_model(params).fit(*augment(Xt[train_idx], yt[train_idx], SEED * 10 + k))
        for s in TUNING_SCENARIOS:
            oof[s][val_idx] = probability(fold_model, corrupt(Xt[val_idx], s, SEED * 100 + k))
    loss = np.mean([log_loss(yt, np.clip(oof[s], 1e-6, 1 - 1e-6)) for s in TUNING_SCENARIOS])
    return loss, oof


# Hyperparameter tuning (random search: the original settings + 24 random candidates)
if RUN_SEARCH:
    rng = np.random.default_rng([SEED, 2])
    candidates = [ORIGINAL_PARAMS] + [sample_params(rng) for _ in range(24)]
    PARAMS = min(candidates, key=lambda p: inner_cv(p)[0])
    print("Best hyperparameters found:", PARAMS)
else:
    PARAMS = TUNED_PARAMS

# Alarm threshold, chosen on out-of-fold training predictions (never on X_test)
THRESHOLD = pick_threshold(yt, inner_cv(PARAMS)[1]["combined"])
print(f"Alarm threshold: {THRESHOLD:.2f}")


def scores(actual, prob):
    pred = (prob >= THRESHOLD).astype(int)
    return {
        "Accuracy": accuracy_score(actual, pred),
        "Precision": precision_score(actual, pred, zero_division=0),
        "Recall": recall_score(actual, pred, zero_division=0),
        "F1-Score": f1_score(actual, pred, zero_division=0),
        "ROC-AUC": roc_auc_score(actual, prob),
    }


# Evaluation (folds). The hyperparameters and threshold were chosen on this same training data, so
# these scores are slightly optimistic. Quote the nested-CV scores from Optimization/ in the thesis.
skf = StratifiedKFold(n_splits=5, shuffle=True, random_state=42)
fold_scores = {"clean": [], "combined": []}
fold_prob = {s: np.full(len(yt), np.nan) for s in fold_scores}

for fold, (train_idx, val_idx) in enumerate(skf.split(Xt, yt), start=1):
    fold_model = build_model(PARAMS).fit(*augment(Xt[train_idx], yt[train_idx], SEED + fold))
    for s in fold_scores:
        prob = probability(fold_model, corrupt(Xt[val_idx], s, 10_000 + fold))
        fold_prob[s][val_idx] = prob
        fold_scores[s].append(scores(yt[val_idx], prob))

cv_summary = {}
for s, title in (("clean", "Clean data"), ("combined", "Simulated sensor problems (noise + outliers + missing)")):
    results = pd.DataFrame(fold_scores[s])
    cv_summary[s] = results.mean().to_dict()
    print(f"\n5-Fold Stratified Cross-Validation Results - {title}:")
    for metric in results.columns:
        values = results[metric]
        print(f"{metric}: {values.mean() * 100:.2f}% (+/- {values.std(ddof=0) * 100:.2f}%)")
    print("\nClassification Report (Aggregated Folds):")
    print(classification_report(yt, (fold_prob[s] >= THRESHOLD).astype(int), labels=[0, 1],
                                target_names=["No Landslide", "Landslide"], zero_division=0))

# Confusion Matrix
fig, axes = plt.subplots(1, 2, figsize=(12, 5))
for ax, (s, title) in zip(axes, (("clean", "Clean data"), ("combined", "Simulated sensor problems"))):
    cm = confusion_matrix(yt, (fold_prob[s] >= THRESHOLD).astype(int), labels=[0, 1])
    sns.heatmap(cm, annot=True, fmt='d', cmap='Blues', ax=ax,
                xticklabels=['No Landslide (0)', 'Landslide (1)'],
                yticklabels=['No Landslide (0)', 'Landslide (1)'])
    ax.set_xlabel('Predicted Label')
    ax.set_ylabel('Actual Label')
    ax.set_title(f'LightGBM Stratified Confusion Matrix\n{title}')
fig.tight_layout()
fig.savefig(CONFUSION_PATH)
plt.show()

# --- Final model: trained on the augmented training split ---
final_model = build_model(PARAMS).fit(*augment(Xt, yt, SEED))

# --- Feature Importances ---
feature_importances = pd.Series(final_model.feature_importances_, index=FEATURES).sort_values(ascending=False)
plt.figure(figsize=(6, 5))
sns.barplot(x=feature_importances.values, y=feature_importances.index, hue=feature_importances.index,
            palette='viridis', legend=False)
plt.title('LightGBM Feature Importances')
plt.xlabel('Importance')
plt.ylabel('Feature')
plt.tight_layout()
plt.savefig(IMPORTANCE_PATH)
plt.show()

# --- Held-out test set (the 20% reserved above, never used for training or tuning) ---
holdout = {s: scores(y_test.to_numpy(), probability(final_model, corrupt(X_test, s, 77_777))) for s in SCENARIOS}
print("\nHeld-out test set (20%):")
print(pd.DataFrame(holdout).T.round(4).to_string())

# The .joblib stays a plain fitted classifier, as before. NOTE: model.predict() uses 0.5; to apply the
# tuned alarm threshold use  model.predict_proba(X)[:, 1] >= threshold  (saved in the metadata file).
joblib.dump(final_model, MODEL_PATH)
METADATA_PATH.write_text(json.dumps({
    "model": "LightGBM",
    "features": FEATURES,
    "threshold": THRESHOLD,
    "params": PARAMS,
    "sensor_sigma_assumed": SENSOR_SIGMA,
    "cv_5fold": cv_summary,
    "holdout": holdout,
}, indent=2), encoding="utf-8")
print(f"\nSaved: {MODEL_PATH.name}, {METADATA_PATH.name}")
