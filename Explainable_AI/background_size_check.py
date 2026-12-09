"""How much do exact SHAP explanations depend on the background rows, and LIME on its random seed?

Run after compare_shap_lime.py. Trains nothing. Output: results/background_size_check.csv
SHAP: 10 different random backgrounds of each size, drawn WITH replacement from the 1,600 training rows
      (so the 1,600-row setting also varies: it shows the effect of having collected different data).
LIME: 10 seeds at each sample count, library-default settings.
The readings are the same 120 used in compare_shap_lime.py.
"""
import time
from pathlib import Path

import numpy as np
import pandas as pd

import compare_shap_lime as T2

RES = Path(__file__).resolve().parent / "results"
d = np.load(RES / "case_explanations.npz", allow_pickle=True)
A, LAB = d["A"], d["labels"]
N_RUNS = 10


def change_share(runs, idx):
    """Share of readings whose main factor (and whose full ranking) differs between any two runs."""
    order = np.argsort(-np.abs(runs), axis=2)
    main = np.mean([len(set(order[:, i, 0])) > 1 for i in idx])
    full = np.mean([len({tuple(o) for o in order[:, i]}) > 1 for i in idx])
    return float(main), float(full)


rows = []
for size in (100, 400, 1600):
    runs, t0 = [], time.perf_counter()
    for s in range(N_RUNS):
        bg = T2.XT[np.random.default_rng(500 + s).choice(len(T2.XT), size, replace=True)]
        runs.append(T2.shap_vals(T2.shap_explainer(bg), A))
    ms = (time.perf_counter() - t0) / (N_RUNS * len(A)) * 1e3
    runs = np.stack(runs)
    for g in ("all", "clear_safe", "clear_risk", "borderline"):
        idx = np.arange(len(A)) if g == "all" else np.where(LAB == g)[0]
        main, full = change_share(runs, idx)
        rows.append(dict(method=f"SHAP exact, {size} background rows", subset=g, main_factor_changes=main, ranking_changes=full,
                         sd_over_total=float((runs.std(0).sum(1) / np.abs(runs).mean(0).sum(1))[idx].mean()), ms_per_reading=ms))

for n in (5000, 20000):
    t0 = time.perf_counter()
    runs = np.stack([T2.lime_vals(A, s, None, True, n)[0] for s in range(N_RUNS)])
    ms = (time.perf_counter() - t0) / (N_RUNS * len(A)) * 1e3
    for g in ("all", "clear_safe", "clear_risk", "borderline"):
        idx = np.arange(len(A)) if g == "all" else np.where(LAB == g)[0]
        main, full = change_share(runs, idx)
        rows.append(dict(method=f"LIME default, {n} samples", subset=g, main_factor_changes=main, ranking_changes=full,
                         sd_over_total=float((runs.std(0).sum(1) / np.abs(runs).mean(0).sum(1))[idx].mean()), ms_per_reading=ms))

out = pd.DataFrame(rows)
out.to_csv(RES / "background_size_check.csv", index=False)
pd.set_option("display.width", 200)
print(out.round(3).to_string(index=False))

# Does the full background change the conclusions on faithfulness? (same metric and references as compare)
y = T2.y_tr.to_numpy()
refs = [np.median(T2.XT, axis=0), T2.XT[y == 0].mean(0), np.median(T2.XT[y == 0], axis=0)]
eff = T2.ablation_effects(A, refs)
full_bg = T2.shap_vals(T2.shap_explainer(T2.XT), A)
pc = {"SHAP_full": T2.per_case_faithfulness(full_bg, eff), "LIME_default": T2.per_case_faithfulness(d["lime_default"], eff),
      "LIME_tuned": T2.per_case_faithfulness(d["lime"], eff)}
print("\nfaithfulness / sign agreement:", {k: (round(float(np.nanmean(v[0])), 3), round(float(np.nanmean(v[1])), 3)) for k, v in pc.items()})
for other in ("LIME_default", "LIME_tuned"):
    for j, name in enumerate(("faithfulness", "sign agreement")):
        print(f"SHAP(all training rows) - {other}, {name}: diff %.3f  95%% CI [%.3f, %.3f]" % T2.paired_ci(pc["SHAP_full"][j], pc[other][j])[:3])
