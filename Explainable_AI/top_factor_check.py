"""Which method names the RIGHT main factor?

"Right" = the factor whose removal really changes the model's output most (mean over three
reference points). Reads case_explanations.npz; nothing is trained. Also measures how often
re-running LIME on the same reading changes its main factor or its ranking of all factors.
"""
import json
from pathlib import Path

import numpy as np
import pandas as pd

import compare_shap_lime as T2

RES = Path(__file__).resolve().parent / "results"
d = np.load(RES / "case_explanations.npz", allow_pickle=True)
A, LAB = d["A"], d["labels"]
y_tr = T2.y_tr.to_numpy()
refs = [np.median(T2.XT, axis=0), T2.XT[y_tr == 0].mean(0), np.median(T2.XT[y_tr == 0], axis=0)]
eff = np.abs(T2.ablation_effects(A, refs)).mean(0)          # (n, 3) real size of each factor's effect
ok = eff.max(1) > 0.02
true_top = eff.argmax(1)

rows = []
for m, W in (("SHAP", d["shap"]), ("LIME_tuned", d["lime"]), ("LIME_default", d["lime_default"])):
    top = np.abs(W).argmax(1)
    for g in ("all", "clear_safe", "clear_risk", "borderline"):
        idx = ok & (np.ones(len(A), bool) if g == "all" else LAB == g)
        if idx.sum() == 0:
            continue
        hit = (top == true_top)[idx]
        rows.append(dict(method=m, subset=g, n=int(idx.sum()), names_right_main_factor=hit.mean()))
hits = pd.DataFrame(rows)

# paired bootstrap on borderline readings: SHAP hit minus LIME hit
def paired(a, b, B=4000):
    r = np.random.default_rng(0); n = len(a)
    ds = a.astype(float) - b.astype(float)
    bs = [ds[r.integers(0, n, n)].mean() for _ in range(B)]
    return ds.mean(), *np.percentile(bs, [2.5, 97.5])
s_hit = np.abs(d["shap"]).argmax(1) == true_top
out = []
for m, W in (("LIME_tuned", d["lime"]), ("LIME_default", d["lime_default"])):
    l_hit = np.abs(W).argmax(1) == true_top
    for g in ("all", "borderline"):
        idx = ok & (np.ones(len(A), bool) if g == "all" else LAB == g)
        m_, lo, hi = paired(s_hit[idx], l_hit[idx])
        out.append(dict(SHAP_minus=m, subset=g, diff=m_, ci_low=lo, ci_high=hi, n=int(idx.sum())))
paired_df = pd.DataFrame(out)

# re-running LIME: does the same reading get a different story?
runs = d["lime_runs"]                                       # (n_seeds, n_cases, 3)
tops = np.abs(runs).argmax(2)
change_top = np.mean([(tops[:, i] != np.bincount(tops[:, i], minlength=3).argmax()).mean() for i in range(len(A))])
any_top_change = np.mean([len(set(tops[:, i])) > 1 for i in range(len(A))])
any_rank_change = np.mean([len({tuple(np.argsort(-np.abs(runs[s, i]))) for s in range(len(runs))}) > 1 for i in range(len(A))])
by_group = {g: dict(readings_whose_main_factor_changes=float(np.mean([len(set(tops[:, i])) > 1 for i in np.where(LAB == g)[0]])),
                    readings_whose_ranking_changes=float(np.mean([len({tuple(np.argsort(-np.abs(runs[s, i]))) for s in range(len(runs))}) > 1 for i in np.where(LAB == g)[0]])))
            for g in ("clear_safe", "clear_risk", "borderline")}
# SHAP across 10 background samples
sruns = d["shap_runs"]
stops = np.abs(sruns).argmax(2)
shap_any = {g: dict(readings_whose_main_factor_changes=float(np.mean([len(set(stops[:, i])) > 1 for i in np.where(LAB == g)[0]])),
                    readings_whose_ranking_changes=float(np.mean([len({tuple(np.argsort(-np.abs(sruns[s, i]))) for s in range(len(sruns))}) > 1 for i in np.where(LAB == g)[0]])))
            for g in ("clear_safe", "clear_risk", "borderline")}
druns = d["lime_runs_default"]
dtops = np.abs(druns).argmax(2)
def_any = {g: dict(readings_whose_main_factor_changes=float(np.mean([len(set(dtops[:, i])) > 1 for i in np.where(LAB == g)[0]])),
                   readings_whose_ranking_changes=float(np.mean([len({tuple(np.argsort(-np.abs(druns[s, i]))) for s in range(len(druns))}) > 1 for i in np.where(LAB == g)[0]])))
           for g in ("clear_safe", "clear_risk", "borderline")}
res = dict(LIME_default_seed_reruns=dict(by_group=def_any), LIME_seed_reruns=dict(any_main_factor_change_share=float(any_top_change), any_ranking_change_share=float(any_rank_change), by_group=by_group),
           SHAP_background_reruns=dict(by_group=shap_any), n_runs=int(len(runs)))
json.dump(res, open(RES / "rerun_change_shares.json", "w"), indent=2)
hits.to_csv(RES / "right_main_factor.csv", index=False)
paired_df.to_csv(RES / "right_main_factor_paired.csv", index=False)
pd.set_option("display.width", 160)
print(hits.pivot(index="subset", columns="method", values="names_right_main_factor").round(3).to_string())
print(paired_df.round(3).to_string(index=False))
print(json.dumps(res, indent=1))

# the borderline example used in the cards
i = int(np.where(LAB == "borderline")[0][np.argsort(d["p"][LAB == "borderline"])[len(np.where(LAB == "borderline")[0]) // 2]])
print("example reading (borderline card): real effects of removing each factor:", dict(zip(T2.FEATURES, np.round(eff[i], 3))))
print("   SHAP:", np.round(d["shap"][i], 3), " LIME:", np.round(d["lime"][i], 3))
