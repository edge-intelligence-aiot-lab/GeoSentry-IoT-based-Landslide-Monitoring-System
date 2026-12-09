"""Task 2, criterion 2 - visualizations and measurable readability properties for SHAP and LIME.

Run after compare_shap_lime.py.  Writes results/visuals/*.png and results/readability_properties.csv

NOTE: no human subjects are involved. This produces (a) the two methods' stock plots and (b) two
matched plain-language "responder cards" for the same reading, plus properties that can be measured
without people. Whether officers *prefer* one needs the TAM / comprehension survey (survey/).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import shap

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import compare_shap_lime as T2  # noqa: E402
from compare_shap_lime import BOUNDS, FEATURES, SENSOR_SIGMA, as_frame  # noqa: E402

RES, VIS = HERE / "results", HERE / "results" / "visuals"
VIS.mkdir(parents=True, exist_ok=True)
INK, INK2, SURF, RED, BLUE = "#0b0b0b", "#52514e", "#fcfcfb", "#d03b3b", "#2a78d6"
NICE = {"Soil_Moisture": "Soil moisture", "Slope_Angle": "Slope angle", "Rainfall": "Rainfall"}
UNIT = {"Soil_Moisture": "", "Slope_Angle": "°", "Rainfall": " mm"}
FMT = {"Soil_Moisture": "{:.2f}", "Slope_Angle": "{:.0f}", "Rainfall": "{:.0f}"}

d = np.load(RES / "case_explanations.npz", allow_pickle=True)
A, LAB, PRED = d["A"], d["labels"], d["p"]
THR = T2.THR


def pick_case(group):
    i = np.where(LAB == group)[0]
    return int(i[np.argsort(PRED[i])[len(i) // 2]])


def risk_word(p):
    return "ALERT" if p >= THR else "no alert"


def flip_value(x, j):
    """Where the alarm decision actually flips if only factor j moves; nan when it never flips."""
    lo, hi = BOUNDS[FEATURES[j]]
    g = np.linspace(lo, hi, 2001)
    B = np.tile(x, (len(g), 1)); B[:, j] = g
    s = T2.f(B) >= THR
    k = np.where(s[1:] != s[:-1])[0]
    return float(g[k[0] + 1]) if len(k) else np.nan


def val(feat, v):
    return FMT[feat].format(v) + UNIT[feat]


def lime_one(i, le):
    """One LIME explanation of reading i: (weights in FEATURES order, rule text in FEATURES order).
    Both come from the SAME explanation object, so a card can never mix two LIME runs."""
    e = le.explain_instance(A[i], lambda Z: np.column_stack([1 - T2.f(Z), T2.f(Z)]), labels=(1,), num_features=3, num_samples=T2.LIME_SAMPLES)
    order = [j for j, _ in e.as_map()[1]]
    w, rules = np.zeros(3), [""] * 3
    for j, (_, v), (txt, _) in zip(order, e.as_map()[1], e.as_list(label=1)):
        w[j], rules[j] = v, txt
    return w, rules


def card(ax, title, sub, p, rows, foot):
    ax.axis("off"); ax.set_xlim(0, 1); ax.set_ylim(0, 1)
    col = RED if p >= THR else "#0ca30c"
    ax.add_patch(plt.Rectangle((0, 0.84), 1, 0.16, color=col))
    ax.text(0.03, 0.92, f"{title}", color="white", fontsize=12.5, va="center", weight="bold")
    ax.text(0.97, 0.92, f"Model score {p*100:.0f}%: {risk_word(p)}", color="white", fontsize=12, va="center", ha="right", weight="bold")
    ax.text(0.03, 0.79, sub, fontsize=8.6, color=INK2, va="center")
    y = 0.68
    for head, txt, sgn, size in rows:
        ax.text(0.03, y, head, fontsize=10.5, color=INK, weight="bold")
        ax.text(0.03, y - 0.06, txt, fontsize=9, color=INK2)
        w = 0.15 * min(1, abs(size))
        ax.add_patch(plt.Rectangle((0.82 if sgn > 0 else 0.82 - w, y - 0.045), w, 0.05, color=RED if sgn > 0 else BLUE, alpha=0.85))
        ax.text(0.82, y + 0.03, "raises risk" if sgn > 0 else "lowers risk", fontsize=7.6, color=RED if sgn > 0 else BLUE, ha="center")
        y -= 0.21
    ax.plot([0.82, 0.82], [0.06, 0.72], color="#c9c8c2", lw=1, ls=":", zorder=0)
    ax.text(0.03, 0.02, foot, fontsize=7.6, color=INK2, va="bottom")


def stock_figures(cid):
    i = pick_case(cid)
    bg = T2.XT
    ex = T2.shap_explainer(bg)
    v = T2.shap_vals(ex, A[i:i + 1])[0]
    expl = shap.Explanation(values=v, base_values=T2.base_value(ex), data=A[i], feature_names=[NICE[f] for f in FEATURES])
    plt.figure(); shap.plots.waterfall(expl, show=False)
    plt.savefig(VIS / f"stock_SHAP_waterfall_{cid}.png", dpi=180, bbox_inches="tight", facecolor="white"); plt.close("all")
    shap.force_plot(T2.base_value(ex), v, A[i], feature_names=[NICE[f] for f in FEATURES], matplotlib=True, show=False)
    plt.savefig(VIS / f"stock_SHAP_force_{cid}.png", dpi=180, bbox_inches="tight", facecolor="white"); plt.close("all")
    e = le_tuned().explain_instance(A[i], lambda Z: np.column_stack([1 - T2.f(Z), T2.f(Z)]), labels=(1,), num_features=3, num_samples=T2.LIME_SAMPLES)
    e.as_pyplot_figure(label=1)
    plt.savefig(VIS / f"stock_LIME_bar_{cid}.png", dpi=180, bbox_inches="tight", facecolor="white"); plt.close("all")


_LE = {}


def le_tuned():
    from lime.lime_tabular import LimeTabularExplainer
    cfg = json.load(open(RES / "internal_diagnostics.json"))["lime_config"]
    return _LE.setdefault("t", LimeTabularExplainer(T2.XT, feature_names=FEATURES, class_names=["No Landslide", "Landslide"], mode="classification",
                          discretize_continuous=cfg["discretize"], kernel_width=cfg["kernel_width"], random_state=7))


def cards(cid, W_shap, le):
    i = pick_case(cid)
    x, p = A[i], PRED[i]
    wl, rules = lime_one(i, le)
    ws = W_shap[i]
    scale_s, scale_l = max(np.abs(ws).max(), 1e-9), max(np.abs(wl).max(), 1e-9)
    rows_s = [(f"{NICE[FEATURES[j]]}: {val(FEATURES[j], x[j])}", f"moves the risk {'up' if ws[j] > 0 else 'down'} by {abs(ws[j])*100:.0f} points",
               np.sign(ws[j]) or 1, ws[j] / scale_s) for j in np.argsort(-np.abs(ws))]
    rows_l = [(f"{NICE[FEATURES[j]]}: {val(FEATURES[j], x[j])}", f"LIME rule: {rules[j]}",
               np.sign(wl[j]) or 1, wl[j] / scale_l) for j in np.argsort(-np.abs(wl))]
    base = T2.base_value(T2.shap_explainer(T2.XT))
    fig, axs = plt.subplots(1, 2, figsize=(12.4, 4.4), facecolor=SURF)
    card(axs[0], "SHAP card", "Points each factor adds to or takes from the landslide probability", p, rows_s,
         f"Starts from the model's average score ({base*100:.0f}%); the points add up to the score shown.")
    card(axs[1], "LIME card", "Rule-style explanation (factor is above/below a cut-off)", p, rows_l,
         "Weights come from a local approximation; they do not add up to the score shown.")
    fig.tight_layout(); fig.savefig(VIS / f"cards_{cid}.png", dpi=180, facecolor=SURF); plt.close(fig)


def main():
    cfg = json.load(open(RES / "internal_diagnostics.json"))
    W_shap = d["shap"]
    for cid in ("clear_safe", "borderline", "clear_risk"):
        i = pick_case(cid)
        stock_figures(cid)
        cards(cid, W_shap, le_tuned())

    # ---------------- measurable properties (no people)
    neutral = pd.read_csv(RES / "method_neutral_comparison.csv").set_index("method")
    gaps = []
    for i in range(len(A)):
        lime_rules_i = lime_one(i, le_tuned())[1]
        for j in range(3):
            fv = flip_value(A[i], j)
            if np.isnan(fv):
                continue
            rule = [lime_rules_i[j]] if lime_rules_i[j] else []
            edges = [float(t) for t in (rule[0].replace("<", " ").replace(">", " ").replace("=", " ").split() if rule else []) if _num(t)]
            if edges:
                gaps.append((FEATURES[j], min(abs(e - fv) for e in edges)))
    gap = pd.DataFrame(gaps, columns=["feature", "gap"]).groupby("feature").gap.agg(["median", "mean", "count"])
    gap.to_csv(RES / "lime_threshold_gap.csv")
    rows = []
    for m, disp in (("SHAP", "SHAP"), ("LIME_tuned", "LIME (tuned)")):
        r = neutral.loc[m]
        rows.append(dict(method=disp,
                         same_explanation_if_run_twice=r["repeat_same_full_ranking"],
                         top_factor_same_if_run_twice=r["repeat_same_top_factor"],
                         physically_impossible_statements=f"{int(r['impossible_statements'])} of {int(r['statements_checked'])}",
                         parts_add_up_to_the_risk=bool(cfg["shap_additivity_max_error"] < 1e-3) if m == "SHAP" else False,
                         states_a_cutoff_value=m != "SHAP",
                         numbers_a_reader_must_interpret_per_factor=2 if m == "SHAP" else 1,
                         ms_per_reading=cfg["shap_ms_per_reading"] if m == "SHAP" else cfg["lime_ms_per_reading"]))
    pd.DataFrame(rows).to_csv(RES / "readability_properties.csv", index=False)
    print(pd.DataFrame(rows).T.to_string())
    print("\nLIME cut-offs vs. the model's real decision point (absolute gap, in the factor's own units):\n", gap.round(3).to_string())


def _num(t):
    try:
        float(t); return True
    except ValueError:
        return False


if __name__ == "__main__":
    main()
