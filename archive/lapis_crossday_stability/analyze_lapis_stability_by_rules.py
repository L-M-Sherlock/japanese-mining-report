#!/usr/bin/env python3
"""Estimate first-cross-day stability by Lapis grading-rule feature groups.

Uses the prepared private snapshot in output/lapis_stability_rule_groups_data.csv.
Group S is the time at which the group's mean fitted recall reaches 90%; it is
not mean per-card S or an independent causal effect of the grouping feature.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd
from patsy import dmatrix
from scipy.optimize import brentq

from analyze_lapis_crossday_stability import curve, fit_regression

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / 'output/lapis_stability_rule_groups_data.csv'
OUTPUT = ROOT / 'output/lapis_stability_by_rules_summary.json'
GROUPS = {
    'kana': ('kana_group', ['Hiragana', 'Katakana']),
    'single_kanji_reading': ('kanji_group', ['1 kana', '2 kana', '3+ kana']),
    'kanji_mandarin_similarity': ('sim_group', ['Q1', 'Q2', 'Q3', 'Q4']),
}
BASE = 'C(grade)+np.log(nlearn)+C(period)+end_easy+lnplan'


def run_group(data, column, groups, bootstrap):
    population = data[data[column].isin(groups)].copy()
    # Positive day intervals ensure the end-of-day learning step graduated.
    q = population[population['sample'] & population.last_plan_ivl.gt(0)].copy()
    q['group'] = pd.Categorical(q[column], categories=groups)
    x = np.asarray(dmatrix('C(group)+' + BASE, q, return_type='dataframe'))
    base_x = np.asarray(dmatrix(BASE, q, return_type='dataframe'))
    t, y = q.t.to_numpy(), q.recall.to_numpy()
    group_labels = q['group'].astype(str).to_numpy()
    date_id, dates = pd.factorize(q.first_date)
    w = np.ones(len(q))

    def marginal_s(beta, weights, alpha):
        s = np.exp(np.clip(x @ beta, -20, 20))
        result = []
        for group in groups:
            mask = (group_labels == group) & (weights > 0)
            root = brentq(lambda v: np.average(curve(np.exp(v),s[mask],alpha),
                                               weights=weights[mask])-.9, -16, 20)
            result.append(float(np.exp(root)))
        return result

    model = fit_regression(x,t,y,.5)
    if not model.success:
        raise RuntimeError(f'{column}: {model.message}')
    point = marginal_s(model.x,w,.5)
    rng = np.random.default_rng(20261117)
    estimates, coefficients, failures = [], [], 0
    for _ in range(bootstrap):
        counts = np.bincount(rng.integers(0,len(dates),len(dates)),minlength=len(dates))
        weights = counts[date_id]
        result = fit_regression(x,t,y,.5,weights,model.x)
        if result.success and all(np.sum(weights[group_labels==g]) > 0 for g in groups):
            estimates.append(marginal_s(result.x,weights,.5))
            coefficients.append(result.x)
        else:
            failures += 1
    intervals = np.quantile(estimates,[.025,.975],axis=0).T if estimates else None
    coefficients = np.asarray(coefficients)
    contrasts = {}
    for i,group in enumerate(groups[1:],start=1):
        contrasts[group] = {
            'conditional_s_ratio':float(np.exp(model.x[i])),
            'bootstrap_95':np.exp(np.quantile(coefficients[:,i],[.025,.975])).tolist(),
        } if len(coefficients) else None
    sensitivity = {}
    for alpha in (.1542,.5,1.0):
        fit = fit_regression(x,t,y,alpha,initial=model.x)
        if not fit.success:
            raise RuntimeError(f'{column}, alpha={alpha}: {fit.message}')
        sensitivity[str(alpha)] = dict(zip(groups,marginal_s(fit.x,w,alpha)))
    rng = np.random.default_rng(12345)
    valid_dates = set(rng.choice(dates,size=round(.2*len(dates)),replace=False))
    valid = q.first_date.isin(valid_dates).to_numpy()
    def heldout(matrix):
        fitted = fit_regression(matrix,t,y,.5,(~valid).astype(float))
        p = curve(t[valid],np.exp(np.clip(matrix[valid]@fitted.x,-20,20)),.5)
        actual = y[valid]
        return {'brier':float(np.mean((actual-p)**2)),
                'log_loss':float(-np.mean(actual*np.log(p)+(1-actual)*np.log1p(-p)))}
    rows = {}
    for i, group in enumerate(groups):
        sub = q[q['group']==group]
        all_cards = population[population[column]==group]
        rows[group] = {
            'sample_n':len(sub), 'pass_n':int(sub.recall.sum()),
            'observed_pass_rate':float(sub.recall.mean()),
            'median_interval_days':float(sub.t.median()),
            'median_learning_actions':float(sub.nlearn.median()),
            'initial_grade_counts':{str(k):int(v) for k,v in sub.groupby('first_grade').size().items()},
            'marginal_stability_days':point[i],
            'bootstrap_95_days':intervals[i].tolist() if intervals is not None else None,
            'full_population_n':len(all_cards),
            'full_population_initial_easy_n':int(all_cards.first_grade.eq(4).sum()),
            'full_population_initial_easy_unreviewed_n':int((all_cards.first_grade.eq(4)&~all_cards.observed).sum()),
        }
    return {'groups':rows,'conditional_contrasts_vs_first_group':contrasts,
            'sensitivity_by_decay':sensitivity,
            'holdout':{'n':int(valid.sum()),'date_split':'random 20%',
                       'with_group':heldout(x),'without_group':heldout(base_x)},
            'bootstrap_replicates':bootstrap,'bootstrap_failures':failures}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input',type=Path,default=DATA)
    parser.add_argument('--output',type=Path,default=OUTPUT)
    parser.add_argument('--bootstrap',type=int,default=300)
    args = parser.parse_args()
    data = pd.read_csv(args.input)
    if not data['sample'].isin([True,False]).all():
        raise ValueError('Expected a Boolean model-sample field.')
    summary = {name:run_group(data,column,groups,args.bootstrap)
               for name,(column,groups) in GROUPS.items()}
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(summary,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(summary,ensure_ascii=False,indent=2))


if __name__=='__main__':
    main()
