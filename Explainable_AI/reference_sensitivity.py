"""How much do the SHAP-vs-LIME conclusions depend on the chosen "normal" reference point?

Re-scores faithfulness, deletion, sign agreement and "names the main factor" against six different
reference points. Run after compare_shap_lime.py and top_factor_check.py; reads case_explanations.npz,
trains nothing. Outputs: results/reference_sensitivity.csv and results/right_main_factor_sensitivity.csv
"""
import os
import sys
import warnings
from pathlib import Path

os.chdir(Path(__file__).resolve().parent)
sys.path.insert(0, ".")
warnings.filterwarnings("ignore")

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

import compare_shap_lime as T2  # noqa: E402

pd.set_option("display.width", 200)

# ---------------- which factor is "main"?
d=np.load('results/case_explanations.npz',allow_pickle=True); A=d['A']; L=d['labels']; yt=T2.y_tr.to_numpy()
C0=T2.XT[yt==0]; refs={'train median':np.median(T2.XT,0),'class-0 mean':C0.mean(0),'class-0 median':np.median(C0,0),
 'class-1 median':np.median(T2.XT[yt==1],0),'train mean':T2.XT.mean(0),
 'random class-0 rows(20)':None}
def eff_for(ref):
    if ref is None:
        r=np.random.default_rng(3); rows=C0[r.choice(len(C0),20,replace=False)]
        return np.abs(T2.ablation_effects(A,list(rows))).mean(0)
    return np.abs(T2.ablation_effects(A,[ref]))[0]
out=[]
for k,r in refs.items():
    e=eff_for(r); ok=e.max(1)>.02; tt=e.argmax(1)
    for m,W in (('SHAP',d['shap']),('LIME_tuned',d['lime']),('LIME_default',d['lime_default'])):
        for g in ('all','borderline'):
            ix=ok&(np.ones(len(A),bool) if g=='all' else L==g)
            out.append(dict(reference=k,method=m,subset=g,hit=(np.abs(W).argmax(1)==tt)[ix].mean(),n=int(ix.sum())))
o=pd.DataFrame(out); print(o.pivot_table(index=['reference','subset'],columns='method',values='hit').round(3).to_string())
print(o.groupby(['reference','subset']).n.first().unstack().to_string())
o.to_csv('results/right_main_factor_sensitivity.csv',index=False)
# rank agreement SHAP vs LIME
for m in ('lime','lime_default'):
    print('SHAP/'+m,'same top factor:',(np.abs(d['shap']).argmax(1)==np.abs(d[m]).argmax(1)).mean().round(3))

# ---------------- faithfulness / deletion / sign agreement
d=np.load('results/case_explanations.npz',allow_pickle=True); A=d['A']; L=d['labels']; yt=T2.y_tr.to_numpy(); C0=T2.XT[yt==0]
refs={'train median':[np.median(T2.XT,0)],'train mean':[T2.XT.mean(0)],'class-0 mean':[C0.mean(0)],'class-0 median':[np.median(C0,0)],
 'class-1 median':[np.median(T2.XT[yt==1],0)],'20 random class-0 rows':list(C0[np.random.default_rng(3).choice(len(C0),20,replace=False)])}
M={'SHAP':d['shap'],'LIME_tuned':d['lime'],'LIME_default':d['lime_default']}
rows=[]
for k,rl in refs.items():
    eff=T2.ablation_effects(A,rl)
    pc={m:T2.per_case_faithfulness(W,eff) for m,W in M.items()}
    dl={m:T2.deletion_auc(A,W,rl,per_case=True) for m,W in M.items()}
    for g in ('all','borderline'):
        ix=np.ones(len(A),bool) if g=='all' else L==g
        for o in ('LIME_tuned','LIME_default'):
            for nm,get in (('faithfulness_corr',lambda m:pc[m][0]),('sign_agreement',lambda m:pc[m][1]),('deletion',lambda m:dl[m])):
                a,lo,hi,n=T2.paired_ci(get('SHAP')[ix],get(o)[ix])
                rows.append(dict(reference=k,subset=g,metric=nm,SHAP_minus=o,diff=a,lo=lo,hi=hi,n=n,verdict='SHAP' if lo>0 else 'LIME' if hi<0 else 'tie'))
R=pd.DataFrame(rows); R.to_csv('results/reference_sensitivity.csv',index=False)
for nm in ('faithfulness_corr','deletion','sign_agreement'):
    print('\n',nm,'-- verdict by reference (SHAP / LIME / tie, from paired 95% CI)')
    print(R[R.metric==nm].pivot_table(index=['subset','SHAP_minus'],columns='reference',values='verdict',aggfunc='first').to_string())
    print(R[R.metric==nm].pivot_table(index=['subset','SHAP_minus'],columns='reference',values='diff').round(3).to_string())
