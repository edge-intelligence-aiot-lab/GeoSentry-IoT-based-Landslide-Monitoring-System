"""Task 2 - compare SHAP and LIME on the ONE winning model from Task 1.

Run:  python compare_shap_lime.py      (after ../Model/xgboost/xgboost_training.py)
Out:  results/*.csv, results/*.json

DESIGN
  - Only the winning model, Model/xgboost/xgboost.joblib, is loaded. Nothing is trained.
  - Both methods explain P(landslide) for the SAME readings: hold-out rows with 1x sensor noise
    (what the dashboard will actually receive). LIME's reference data and SHAP's background
    both come from the training split only.
  - SHAP uses the library's EXACT algorithm in probability space. TreeSHAP with probability output is
    reported too ("SHAP_tree"): its values add up, but the split between factors is approximate.
  - LIME is reported in two settings: tuned on TRAINING rows (discretization x kernel width) and
    library default. On the test readings tuning did NOT beat the default, so judge LIME by both.
  - Readings with a dead moisture sensor are tested separately (missing_sensor_test.csv).
  - Metrics are split into (a) method-neutral, scored against the model itself and (b) internal
    diagnostics that only make sense for one method (SHAP additivity, LIME local R2). Only (a)
    is used to compare the methods.
  - Fixing a random seed makes LIME *look* repeatable but does not make it reliable, so
    repeatability is measured across the arbitrary choices a user would make: LIME's random
    seed, and SHAP's background sample.
"""
from __future__ import annotations

import json
import time
import warnings
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import shap
from lime.lime_tabular import LimeTabularExplainer
from sklearn.metrics import roc_auc_score
from sklearn.model_selection import train_test_split
from sklearn.pipeline import Pipeline

HERE = Path(__file__).resolve().parent
MODEL_DIR = HERE.parent / "Model"

warnings.filterwarnings("ignore")
RES = HERE / "results"
SEED = 42
N_CASES, N_LIME_SEEDS, LIME_SAMPLES = 120, 10, 5000
N_BG = 1600  # every training row. With 100 rows SHAP was unstable (see background_size_check.py).

MODEL = joblib.load(MODEL_DIR / "xgboost" / "xgboost.joblib")
META = json.loads((MODEL_DIR / "xgboost" / "xgboost_metadata.json").read_text(encoding="utf-8"))
# Inputs and assumed sensor noise come from the model's own metadata, so they always match the trained model.
FEATURES = META["features"]
SENSOR_SIGMA = META["sensor_sigma_assumed"]
BOUNDS = {"Soil_Moisture": (0.0, 1.0), "Slope_Angle": (0.0, 90.0), "Rainfall": (0.0, 400.0)}  # as in the training scripts


def load_split():
    """The same 80/20 split as the training scripts."""
    df = pd.read_csv(MODEL_DIR / "Modified_landslide_dataset_1.csv")
    X, y = df[FEATURES].astype(float), df["Landslide"].astype(int)
    return train_test_split(X, y, test_size=0.2, stratify=y, random_state=SEED)


def as_frame(a):
    return pd.DataFrame(a, columns=FEATURES)


def add_noise(X, rng, scale=1.0):
    """Simulated sensor noise, the same model as in the training scripts."""
    a = np.array(X, dtype=float, copy=True)
    a[:, 0] += rng.normal(0, SENSOR_SIGMA["Soil_Moisture"] * scale, len(a))
    a[:, 1] += rng.normal(0, SENSOR_SIGMA["Slope_Angle"] * scale, len(a))
    a[:, 2] = (a[:, 2] * (1 + rng.normal(0, SENSOR_SIGMA["Rainfall_mul"] * scale, len(a)))
               + rng.normal(0, SENSOR_SIGMA["Rainfall_add"] * scale, len(a)))
    for j, feat in enumerate(FEATURES):
        a[:, j] = np.clip(a[:, j], *BOUNDS[feat])
    return a


X_tr, X_ho, y_tr, y_ho = load_split()
XT = X_tr.to_numpy(float)
THR = META["threshold"]


def f(A):
    return MODEL.predict_proba(as_frame(np.atleast_2d(np.asarray(A, float))))[:, 1]


def prepare(A):
    """Data as the tree model sees it (identity unless the winner has an imputer step)."""
    A = as_frame(np.asarray(A, float))
    return pd.DataFrame(MODEL[:-1].transform(A), columns=FEATURES) if isinstance(MODEL, Pipeline) else A


CORE = MODEL[-1] if isinstance(MODEL, Pipeline) else MODEL


class ExactShap:
    """Exact Shapley values of P(landslide), averaged over the background rows."""

    def __init__(self, bg):
        self.explainer = shap.explainers.Exact(f, shap.maskers.Independent(np.asarray(bg, float), max_samples=len(bg)))
        self.expected_value = float(f(bg).mean())

    def shap_values(self, A, check_additivity=False):
        return self.explainer(np.asarray(A, float), silent=True).values


def shap_explainer(bg):
    return ExactShap(bg)


def tree_explainer(bg):
    return shap.TreeExplainer(CORE, prepare(bg[np.random.default_rng(1).choice(len(bg), 100, replace=False)]), model_output="probability", feature_perturbation="interventional")


def shap_vals(expl, A):
    v = np.asarray(expl.shap_values(prepare(A), check_additivity=False))
    if v.ndim == 3:
        v = v[..., 1] if v.shape[-1] == 2 else v[1]
    return v


def base_value(expl):
    return float(np.ravel(expl.expected_value)[-1])


def lime_vals(A, rs, width=None, discretize=True, n=LIME_SAMPLES):
    """Return (weights[n_cases, 3], local R2). Weights are in FEATURES order."""
    le = LimeTabularExplainer(XT, feature_names=FEATURES, class_names=["No Landslide", "Landslide"], mode="classification",
                              discretize_continuous=discretize, kernel_width=width, random_state=rs)
    W, R2 = np.zeros((len(A), 3)), np.zeros(len(A))
    for i, row in enumerate(A):
        e = le.explain_instance(row, lambda Z: np.column_stack([1 - f(Z), f(Z)]), labels=(1,), num_features=3, num_samples=n)
        for j, w in e.as_map()[1]:
            W[i, j] = w
        R2[i] = e.score[1] if isinstance(e.score, dict) else e.score
    return W, R2


def spearman_rank_agree(a, b):
    """Top-feature agreement and full-order agreement between two attribution matrices."""
    top = (np.abs(a).argmax(1) == np.abs(b).argmax(1)).mean()
    full = np.mean([(np.argsort(-np.abs(x)) == np.argsort(-np.abs(y))).all() for x, y in zip(a, b)])
    sign = (np.sign(np.where(np.abs(a) < 1e-9, 0, a)) == np.sign(np.where(np.abs(b) < 1e-9, 0, b))).mean()
    return top, full, sign


def cos(a, b):
    na, nb = np.linalg.norm(a, axis=1), np.linalg.norm(b, axis=1)
    ok = (na > 1e-12) & (nb > 1e-12)
    return np.where(ok, (a * b).sum(1) / np.where(ok, na * nb, 1), np.nan)


def repeatability(runs):
    """Agreement between pairs of independent re-runs of the SAME explanation."""
    tops, fulls, signs, cs, rel_sd = [], [], [], [], []
    for a in range(len(runs)):
        for b in range(a + 1, len(runs)):
            t, fu, s = spearman_rank_agree(runs[a], runs[b])
            tops.append(t); fulls.append(fu); signs.append(s)
            cs.append(np.nanmean(cos(runs[a], runs[b])))
    stack = np.stack(runs)
    sd, mag = stack.std(0), np.abs(stack).mean(0).sum(1, keepdims=True)
    rel_sd = float(np.mean(sd.sum(1) / np.maximum(mag[:, 0], 1e-9)))
    return dict(same_top_factor=float(np.mean(tops)), same_full_ranking=float(np.mean(fulls)),
                same_signs=float(np.mean(signs)), cosine=float(np.mean(cs)), relative_sd=rel_sd)


# --------------------------------------------------------------------- method-neutral tests
def ablation_effects(A, refs):
    """True effect of each factor on the model: f(x) - f(x with factor j set to a reference)."""
    base = f(A)
    out = np.zeros((len(refs), len(A), 3))
    for r, ref in enumerate(refs):
        for j in range(3):
            B = A.copy(); B[:, j] = ref[j]
            out[r, :, j] = base - f(B)
    return out


def per_case_faithfulness(W, eff):
    """Per-reading correlation (and sign agreement) between attributions and the real one-factor
    effects, averaged over the reference points. NaN when a reading has no measurable effect."""
    n = W.shape[0]
    corr, sign = np.full(n, np.nan), np.full(n, np.nan)
    for i in range(n):
        cs, ok, tot = [], 0, 0
        for r in range(eff.shape[0]):
            e, w = eff[r, i], W[i]
            if np.ptp(e) > 1e-6 and np.ptp(w) > 1e-9:
                cs.append(np.corrcoef(e, w)[0, 1])
            for j in range(3):
                if abs(e[j]) > 0.02:
                    tot += 1
                    ok += np.sign(e[j]) == np.sign(w[j])
        if cs:
            corr[i] = np.mean(cs)
        if tot:
            sign[i] = ok / tot
    return corr, sign


def faithfulness(W, eff):
    c, sg = per_case_faithfulness(W, eff)
    return dict(faithfulness_corr=float(np.nanmean(c)), sign_agreement=float(np.nanmean(sg)), n_effects_checked=int(np.isfinite(sg).sum()))


def paired_ci(a, b, B=4000, seed=0):
    """Bootstrap 95% CI of mean(a - b) over readings (paired)."""
    d = np.asarray(a) - np.asarray(b)
    d = d[np.isfinite(d)]
    r = np.random.default_rng(seed)
    m = [d[r.integers(0, len(d), len(d))].mean() for _ in range(B)]
    return float(d.mean()), float(np.percentile(m, 2.5)), float(np.percentile(m, 97.5)), int(len(d))


def deletion_auc(A, W, refs, per_case=False):
    """Remove factors in the order the method ranks them; area under the |p_orig - p| curve.
    Higher = the method found the factors that really hold up the prediction."""
    base = f(A)
    tot = []
    for ref in refs:
        order = np.argsort(-np.abs(W), axis=1)
        B, d = A.copy(), []
        for k in range(3):
            B[np.arange(len(A)), order[:, k]] = np.asarray(ref)[order[:, k]]
            d.append(np.abs(base - f(B)))
        tot.append(np.mean(d, axis=0))
    return np.mean(tot, axis=0) if per_case else float(np.mean(tot))


def impossible_statements(A, W, bg):
    """The model is monotone: a factor near the TOP of its range cannot lower risk and one
    near the BOTTOM cannot raise it. Counts explanations that say the impossible."""
    q10, q90 = np.percentile(bg, 10, axis=0), np.percentile(bg, 90, axis=0)
    hi, lo = A >= q90, A <= q10
    bad = (hi & (W < -0.01)) | (lo & (W > 0.01))
    return int(bad.sum()), int((hi | lo).sum())


def robustness(A, expl_fn, rng, n_pert=5):
    """Small sensor jitter (0.5x noise): how similar is the explanation? Prediction changes are
    not penalized; only a change in the explanation's SHAPE and top factor is."""
    base = expl_fn(A)
    cs, top = [], []
    for k in range(n_pert):
        B = add_noise(A, rng, 0.5)
        W = expl_fn(B)
        cs.append(cos(base, W))
        top.append((np.abs(base).argmax(1) == np.abs(W).argmax(1)).mean())
    per_case = np.nanmean(np.stack(cs), axis=0)
    return dict(cosine=float(np.nanmean(per_case)), same_top_factor=float(np.mean(top))), per_case


def main():
    RES.mkdir(exist_ok=True)
    rng = np.random.default_rng(SEED)

    # ---- readings to explain. Clear cases: hold-out + 1x sensor noise. Borderline cases: the same
    # hold-out rows under heavier noise plus random "mixed-signal" readings from the operating
    # range (e.g. steep but dry), because the hold-out has almost no hard cases: only 3 of 400
    # noisy hold-out rows fall at 10-90% risk (the first run used just those 3 borderline cases).
    Xn = add_noise(X_ho.to_numpy(float), np.random.default_rng(4242))
    Xb = add_noise(X_ho.to_numpy(float), np.random.default_rng(4243), 3.0)
    rngm = np.random.default_rng(777)
    Xm = np.column_stack([rngm.uniform(0, 1, 2000), rngm.uniform(5, 60, 2000), rngm.uniform(50, 300, 2000)])
    pn, pb, pm = f(Xn), f(Xb), f(Xm)
    in_mid = lambda q: (q >= 0.1) & (q <= 0.9)  # noqa: E731
    pool = np.vstack([Xn, Xb[in_mid(pb)], Xm[in_mid(pm)]])
    src = np.array(["holdout_1x"] * len(Xn) + ["holdout_3x"] * int(in_mid(pb).sum()) + ["random_mixed"] * int(in_mid(pm).sum()))
    ppool = f(pool)
    groups = {"clear_safe": np.where((ppool < 0.1) & (src == "holdout_1x"))[0],
              "clear_risk": np.where((ppool > 0.9) & (src == "holdout_1x"))[0],
              "borderline": np.where((ppool >= 0.1) & (ppool <= 0.9))[0]}
    quota = {"clear_safe": N_CASES // 4, "clear_risk": N_CASES // 4, "borderline": N_CASES // 2}
    pick = np.concatenate([rng.choice(v, min(quota[g], len(v)), replace=False) for g, v in groups.items()])
    A = pool[pick]
    labels = np.concatenate([[g] * min(quota[g], len(v)) for g, v in groups.items()])
    y_pick = np.concatenate([y_ho.to_numpy(), y_ho.to_numpy()[in_mid(pb)], np.full(int(in_mid(pm).sum()), -1)])[pick]
    print("cases per group:", pd.Series(labels).value_counts().to_dict(), "| borderline pool:", len(groups["borderline"]),
          "| borderline sources:", pd.Series(src[pick][labels == "borderline"]).value_counts().to_dict())

    # ---- LIME tuning on training rows (not on the test readings)
    T = add_noise(XT, np.random.default_rng(5))[np.random.default_rng(6).choice(len(XT), 45, replace=False)]
    grid = []
    for disc in (True, False):
        for w in (None, 0.4, 0.8, 1.6, 3.0):
            R = lime_vals(T, 1, w, disc)[1]
            # Fit quality alone rewards trivial fits, so also check the sign faithfulness.
            eff = ablation_effects(T, [np.median(XT, 0), XT[y_tr.to_numpy() == 0].mean(0)])
            Wt, _ = lime_vals(T, 1, w, disc)
            grid.append(dict(discretize=disc, kernel_width="default" if w is None else w, mean_R2=R.mean(),
                             **{f"sel_{k}": v for k, v in faithfulness(Wt, eff).items()}))
    grid = pd.DataFrame(grid)
    grid.to_csv(RES / "lime_tuning.csv", index=False)
    best = grid.sort_values("sel_faithfulness_corr", ascending=False).iloc[0]
    print(grid.round(3).to_string(index=False))
    bw = None if best.kernel_width == "default" else float(best.kernel_width)
    bd = bool(best.discretize)
    print("chosen LIME:", dict(discretize=bd, kernel_width=bw))

    # ---- reference points for the ablation tests (several, so no method's own definition is used alone)
    refs = [np.median(XT, axis=0), XT[y_tr.to_numpy() == 0].mean(0), np.median(XT[y_tr.to_numpy() == 0], axis=0)]
    eff = ablation_effects(A, refs)

    # ---- explanations
    bg_main = XT
    ex_main = shap_explainer(bg_main)
    Wshap = shap_vals(ex_main, A)
    Wlime, r2 = lime_vals(A, SEED, bw, bd)
    Wlime_def, r2_def = lime_vals(A, SEED, None, True)
    ex_tree = tree_explainer(bg_main)
    methods = {"SHAP": Wshap, "SHAP_tree": shap_vals(ex_tree, A), "LIME_tuned": Wlime, "LIME_default": Wlime_def}

    # ---- (1) repeatability under re-runs
    lime_runs = [lime_vals(A, s, bw, bd)[0] for s in range(N_LIME_SEEDS)]
    lime_runs_def = [lime_vals(A, s, None, True)[0] for s in range(N_LIME_SEEDS)]
    # Resampled WITH replacement, so this shows the effect of having collected different training data.
    bgs = [XT[np.random.default_rng(100 + s).choice(len(XT), N_BG, replace=True)] for s in range(N_LIME_SEEDS)]
    shap_runs = [shap_vals(shap_explainer(b), A) for b in bgs]
    tree_runs = [shap_vals(tree_explainer(b), A) for b in bgs]
    rep = {"SHAP": repeatability(shap_runs), "SHAP_tree": repeatability(tree_runs), "LIME_tuned": repeatability(lime_runs), "LIME_default": repeatability(lime_runs_def)}
    rep_group = []
    for g in groups:
        idx = labels == g
        rep_group.append(dict(group=g, **{f"{n}_{k}": v for n, runs in (("SHAP", shap_runs), ("LIME_tuned", lime_runs), ("LIME_default", lime_runs_def))
                                          for k, v in repeatability([r[idx] for r in runs]).items()}))

    # ---- (2) neutral faithfulness
    rows, percase = [], {}
    for m, W in methods.items():
        imp, n = impossible_statements(A, W, XT)
        rob, rob_pc = robustness(A, (lambda B, e=ex_main if m == "SHAP" else ex_tree: shap_vals(e, B)) if m.startswith("SHAP")
                         else (lambda B: lime_vals(B, 7, bw if m == "LIME_tuned" else None, bd if m == "LIME_tuned" else True)[0]),
                         np.random.default_rng(9))
        rows.append(dict(method=m, **{f"repeat_{k}": v for k, v in rep[m].items()}, **faithfulness(W, eff),
                         deletion_score=deletion_auc(A, W, refs), impossible_statements=imp, statements_checked=n,
                         **{f"jitter_{k}": v for k, v in rob.items()}))
        c_, s_ = per_case_faithfulness(W, eff)
        percase[m] = dict(faithfulness_corr=c_, sign_agreement=s_, jitter_cosine=rob_pc,
                          deletion=deletion_auc(A, W, refs, per_case=True))
    neutral = pd.DataFrame(rows)

    # ---- paired bootstrap over readings: positive difference = SHAP better
    ci = []
    for other in ("LIME_tuned", "LIME_default"):
        subsets = [("all", np.ones(len(A), bool))] + [(g, labels == g) for g in groups]
        for gname, idx in subsets:
            for k in percase["SHAP"]:
                m, lo, hi, n_ = paired_ci(percase["SHAP"][k][idx], percase[other][k][idx])
                ci.append(dict(metric=k, subset=gname, SHAP_minus=other, diff=m, ci_low=lo, ci_high=hi, n_readings=n_,
                               verdict="SHAP better" if lo > 0 else "LIME better" if hi < 0 else "no clear difference"))
    cis = pd.DataFrame(ci)
    cis.to_csv(RES / "paired_confidence_intervals.csv", index=False)

    # ---- (3) global ranking vs. model-agnostic permutation importance
    bigN = add_noise(X_ho.to_numpy(float), np.random.default_rng(11))
    base_auc = roc_auc_score(y_ho, f(bigN))
    perm = []
    for j in range(3):
        drops = []
        for s in range(20):
            B = bigN.copy(); B[:, j] = np.random.default_rng(s).permutation(B[:, j])
            drops.append(base_auc - roc_auc_score(y_ho, f(B)))
        perm.append(np.mean(drops))
    Wg_shap = shap_vals(ex_main, bigN[:200])
    Wg_lime = lime_vals(bigN[:200], SEED, bw, bd)[0]
    glob = pd.DataFrame({"feature": FEATURES, "permutation_AUC_drop": perm, "mean_abs_SHAP": np.abs(Wg_shap).mean(0),
                         "mean_abs_LIME": np.abs(Wg_lime).mean(0)})
    for c in glob.columns[1:]:
        glob[c + "_rank"] = glob[c].rank(ascending=False).astype(int)
    glob.to_csv(RES / "global_importance.csv", index=False)

    # ---- (4) cost, plus each method's own internal diagnostic
    ex_t0 = time.perf_counter()
    for _ in range(50):
        shap_vals(ex_main, A[:1])
    t_shap = (time.perf_counter() - ex_t0) / 50 * 1e3
    t0 = time.perf_counter(); lime_vals(A[:10], 3, bw, bd); t_lime = (time.perf_counter() - t0) / 10 * 1e3
    add_err = np.abs(base_value(ex_main) + Wshap.sum(1) - f(A))
    diag = dict(shap_ms_per_reading=t_shap, lime_ms_per_reading=t_lime, shap_additivity_max_error=float(add_err.max()),
                lime_tuned_mean_local_R2=float(r2.mean()), lime_tuned_min_local_R2=float(r2.min()),
                lime_default_mean_local_R2=float(r2_def.mean()), shap_base_value=base_value(ex_main),
                lime_config=dict(discretize=bd, kernel_width=bw, num_samples=LIME_SAMPLES), shap_config="Exact explainer, probability space, all 1600 training rows as background (SHAP_tree: 100 rows)",
                n_cases=int(len(A)), model=META["model"], tree_vs_exact_mean_abs_diff=float(np.abs(methods["SHAP_tree"] - Wshap).mean()))
    # ---- dead moisture sensor: does the explanation admit that the reading is missing?
    D = A.copy(); D[:, 0] = np.nan
    ex_l = LimeTabularExplainer(XT, feature_names=FEATURES, class_names=["No Landslide", "Landslide"], mode="classification", random_state=SEED)
    invented, gaps, main_is_missing = 0, [], 0
    for row in D:
        e = ex_l.explain_instance(row, lambda Z: np.column_stack([1 - f(Z), f(Z)]), labels=(1,), num_features=3, num_samples=LIME_SAMPLES)
        rule = [t for (j, _), (t, _) in zip(e.as_map()[1], e.as_list(label=1)) if j == 0][0]
        invented += any(ch in rule for ch in "<>")
        main_is_missing += e.as_map()[1][0][0] == 0
        gaps.append(abs(float(e.local_pred[0]) - f(row)[0]))
    Sd = shap_vals(ex_main, D)
    pd.DataFrame([
        dict(method="SHAP", readings=len(D), states_a_value_for_the_dead_sensor=0, dead_sensor_named_main_factor=int((np.abs(Sd).argmax(1) == 0).sum()),
             mean_gap_to_model_score=float(np.abs(base_value(ex_main) + Sd.sum(1) - f(D)).mean())),
        dict(method="LIME_default", readings=len(D), states_a_value_for_the_dead_sensor=int(invented), dead_sensor_named_main_factor=int(main_is_missing),
             mean_gap_to_model_score=float(np.mean(gaps)))]).to_csv(RES / "missing_sensor_test.csv", index=False)
    print("\nDead moisture sensor\n", pd.read_csv(RES / "missing_sensor_test.csv").T.to_string())
    neutral.to_csv(RES / "method_neutral_comparison.csv", index=False)
    pd.DataFrame(rep_group).to_csv(RES / "repeatability_by_group.csv", index=False)
    json.dump(diag, open(RES / "internal_diagnostics.json", "w"), indent=2)
    np.savez(RES / "case_explanations.npz", A=A, labels=labels, shap=Wshap, lime=Wlime, lime_default=Wlime_def, p=f(A),
             shap_runs=np.stack(shap_runs), lime_runs=np.stack(lime_runs), lime_runs_default=np.stack(lime_runs_def), shap_tree=methods["SHAP_tree"], pick=pick, y=y_pick, src=src[pick])
    pd.set_option("display.width", 200)
    print("\nMethod-neutral comparison\n", neutral.round(4).T.to_string())
    print("\nPaired bootstrap (SHAP - LIME), 95% CI\n", cis.round(3).to_string(index=False))
    print("\nRepeatability by case type\n", pd.DataFrame(rep_group).round(3).T.to_string())
    print("\nGlobal importance\n", glob.round(4).to_string(index=False))
    print("\nInternal diagnostics / cost\n", json.dumps(diag, indent=1))


if __name__ == "__main__":
    main()
