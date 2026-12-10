#!/usr/bin/env python3
"""Fit first-cross-day Lapis forgetting curves from a prepared Anki snapshot.

Input: output/lapis_crossday_stability_model_data.csv.  Dependencies are numpy,
pandas, scipy, and patsy.  The data file is a private, ignored workspace output.
The reported group S is the time at which the group's mean predicted recall is
90%, not the mean individual stability or a causal effect of the first rating.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd
from patsy import dmatrix
from scipy.optimize import brentq, minimize, minimize_scalar
from scipy.special import expit

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_INPUT = ROOT / 'output/lapis_crossday_stability_model_data.csv'
DEFAULT_OUTPUT = ROOT / 'output/lapis_crossday_stability_summary.json'
CUTOFF = '2026-08-31'
EARLY_EASY_CUTOFF = '2025-10-31'
FORMULA = ('C(grade)+np.log(nlearn)+C(period)+C(script)+'
           'end_easy+lnplan+plan_short')


def curve(t: np.ndarray, s: np.ndarray, alpha: float) -> np.ndarray:
    factor = 0.9 ** (-1 / alpha) - 1
    return (1 + factor * np.asarray(t) / np.asarray(s)) ** (-alpha)


def fit_regression(x, t, y, alpha, weights=None, initial=None):
    weights = np.ones(len(y)) if weights is None else weights
    initial = np.zeros(x.shape[1]) if initial is None else initial
    log_factor_t = np.log((0.9 ** (-1 / alpha) - 1) * t)

    def objective(beta):
        z = log_factor_t - np.clip(x @ beta, -20, 20)
        log_r = -alpha * np.logaddexp(0, z)
        p = np.exp(log_r)
        loss = -np.sum((y * log_r + (1-y) * np.log(-np.expm1(log_r))) * weights)
        score = alpha * expit(z) * (y-p) / (1-p) * weights
        return loss, -x.T @ score

    return minimize(objective, initial, method='L-BFGS-B', jac=True,
                    options={'gtol': 1e-5, 'ftol': 1e-12, 'maxiter': 1000})


def group_s(x, beta, grades, weights, alpha):
    individual_s = np.exp(np.clip(x @ beta, -20, 20))
    result = []
    for grade in (1, 2, 3):
        mask = (grades == grade) & (weights > 0)
        s, w = individual_s[mask], weights[mask]
        log_t = brentq(lambda v: np.average(curve(np.exp(v), s, alpha), weights=w)
                       - 0.9, -16, 20)
        result.append(float(np.exp(log_t)))
    return result


def fit_single_group(t, y, alpha, weights=None):
    weights = np.ones(len(y)) if weights is None else weights
    def objective(log_s):
        p = np.clip(curve(t, np.exp(log_s), alpha), 1e-12, 1-1e-12)
        return -np.sum((y*np.log(p) + (1-y)*np.log1p(-p))*weights)
    result = minimize_scalar(objective, bounds=(-14, 18), method='bounded')
    return float(np.exp(result.x))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, default=DEFAULT_INPUT)
    parser.add_argument('--output', type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument('--bootstrap', type=int, default=300)
    args = parser.parse_args()
    data = pd.read_csv(args.input)
    data['t'] = data.hours_last / 24
    data['nlearn'] = data.prior_count
    data['period'] = pd.cut(pd.to_datetime(data.first_date),
        pd.to_datetime(['2025-08-01','2026-01-01','2026-04-01',
                        '2026-07-01','2026-11-17']), right=False,
        labels=['2025-08–12','2026-01–03','2026-04–06','2026-07–11']).astype(str)
    data['grade'] = data.first_grade.astype(str)
    data['end_easy'] = data.last_grade.eq(4).astype(int)
    data['script'] = data.script.fillna('其他')
    data['lnplan'] = np.log(np.maximum(data.last_plan_ivl, 1))
    data['plan_short'] = data.last_plan_ivl.le(0).astype(int)
    eligible = data[data.first_date.le(CUTOFF) & data.first_grade.isin([1,2,3])]
    assert eligible.observed.all(), 'The selected mature cohort is no longer complete.'
    sample = eligible[eligible.t.ge(.5)].copy()
    X = dmatrix(FORMULA, sample, return_type='dataframe')
    x, t = np.asarray(X), sample.t.to_numpy()
    y, grades = sample.recall.to_numpy(), sample.first_grade.to_numpy()
    date_id, dates = pd.factorize(sample.first_date)
    w = np.ones(len(sample))
    fitted = fit_regression(x, t, y, .5)
    if not fitted.success:
        raise RuntimeError(fitted.message)
    estimate = group_s(x, fitted.x, grades, w, .5)
    rng = np.random.default_rng(20261116)
    bootstrap, failures = [], 0
    for _ in range(args.bootstrap):
        counts = np.bincount(rng.integers(0,len(dates),len(dates)),minlength=len(dates))
        weights = counts[date_id]
        result = fit_regression(x,t,y,.5,weights,initial=fitted.x)
        if result.success:
            bootstrap.append(group_s(x,result.x,grades,weights,.5))
        else:
            failures += 1
    intervals = np.quantile(np.asarray(bootstrap),[.025,.975],axis=0).T.tolist() if bootstrap else None
    shapes = {}
    for alpha in (.1542, .5, 1.0):
        result = fit_regression(x,t,y,alpha,initial=fitted.x)
        if not result.success:
            raise RuntimeError(f'Shape {alpha}: {result.message}')
        shapes[str(alpha)] = group_s(x,result.x,grades,w,alpha)
    rng = np.random.default_rng(4319)
    valid_dates = set(rng.choice(dates,size=round(len(dates)*.2),replace=False))
    valid = sample.first_date.isin(valid_dates).to_numpy()
    holdout_fit = fit_regression(x,t,y,.5,(~valid).astype(float),initial=fitted.x)
    pred = curve(t[valid],np.exp(np.clip(x[valid]@holdout_fit.x,-20,20)),.5)
    actual = y[valid]
    rates = sample.loc[~valid].groupby('first_grade').recall.mean()
    baseline = sample.loc[valid,'first_grade'].map(rates).to_numpy()
    def metrics(p):
        return {'brier':float(np.mean((actual-p)**2)),
                'log_loss':float(-np.mean(actual*np.log(p)+(1-actual)*np.log1p(-p)))}
    early_easy = data[data.first_grade.eq(4)&data.first_date.le(EARLY_EASY_CUTOFF)]
    assert early_easy.observed.all(), 'The selected early Easy cohort is no longer complete.'
    easy_sample = early_easy[early_easy.t.ge(.5)]
    e_t,e_y = easy_sample.t.to_numpy(),easy_sample.recall.to_numpy()
    easy_point = fit_single_group(e_t,e_y,.5)
    e_date_id,e_dates = pd.factorize(easy_sample.first_date)
    rng = np.random.default_rng(20261116)
    easy_boot, easy_no_failure = [], 0
    for _ in range(args.bootstrap):
        counts = np.bincount(rng.integers(0,len(e_dates),len(e_dates)),minlength=len(e_dates))
        weights = counts[e_date_id]
        if np.sum((1-e_y)*weights)==0:
            easy_no_failure += 1
            easy_boot.append(float('inf'))
        else:
            easy_boot.append(fit_single_group(e_t,e_y,.5,weights))
    lower = float(np.quantile(easy_boot,.025)) if easy_boot else None
    # np.quantile interpolates against infinity and can emit NaN; when the
    # upper order statistic is unbounded, report a null upper endpoint.
    if easy_boot and sum(not np.isfinite(v) for v in easy_boot) < .025*len(easy_boot):
        upper = float(np.quantile(easy_boot,.975))
    else:
        upper = None
    result = {
        'as_of_latest_review':'2026-11-16 02:52:47 Asia/Shanghai',
        'mature_cohort_first_date_through':CUTOFF,
        'first_crossday_min_hours_from_last_same_day_answer':12,
        'mature_cohort_total_by_grade':{str(k):int(v) for k,v in eligible.groupby('first_grade').size().items()},
        'model_sample_by_grade':{str(k):int(v) for k,v in sample.groupby('first_grade').size().items()},
        'group_marginal_stability_days':dict(zip(('1','2','3'),estimate)),
        'cluster_bootstrap_95_days':dict(zip(('1','2','3'),intervals)) if intervals else {},
        'bootstrap_replicates':args.bootstrap,'bootstrap_failures':failures,
        'sensitivity_stability_days_by_decay':shapes,
        'holdout':{'n':int(valid.sum()),'study_date_split':'random 20%',
                   'model':metrics(pred),'initial_grade_constant_baseline':metrics(baseline)},
        'early_easy':{'first_date_through':EARLY_EASY_CUTOFF,'n':len(easy_sample),
                      'passes':int(easy_sample.recall.sum()),'stability_days':easy_point,
                      'cluster_bootstrap_95_days':[lower,upper],
                      'bootstrap_no_failure':easy_no_failure},
        'unreviewed_easy':int((data.first_grade.eq(4)&~data.observed).sum()),
        'model_coefficients':dict(zip(X.columns,map(float,fitted.x))),
        'formula':FORMULA,
    }
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__ == '__main__':
    main()
