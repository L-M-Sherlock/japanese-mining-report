#!/usr/bin/env python3
"""Forward-test first-day feedback vs feedback plus Japanese grading rules.

The input is an extracted, private Anki snapshot. The model fixes FSRS-6's
forgetting-curve exponent and estimates each card's end-of-day stability from
features available on the first learning day. Actual review time is supplied to
both models when predicting the outcome. Folds and tuning are chronological.
"""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import numpy as np
import pandas as pd
from scipy.optimize import minimize
from scipy.special import expit

ROOT=Path(__file__).resolve().parents[2]
INPUT=ROOT/'output/lapis_rule_prediction_5am_data.csv'
OUTPUT=ROOT/'output/lapis_rule_prediction_metrics.json'
PREDICTIONS=ROOT/'output/lapis_rule_prediction_oof.csv'
ALPHA=0.16109202802181244
FACTOR=.9**(-1/ALPHA)-1
FOLDS=[('2026-03-01','2026-04-30','2025-12-31'),
       ('2026-05-01','2026-06-30','2026-02-28'),
       ('2026-07-01','2026-08-31','2026-04-30')]
LAMBDAS=[.1,1.,10.,100.]


def features(data):
    d=data
    base=pd.DataFrame(index=d.index)
    for r in (1,2,3,4):
        base[f'first_{r}']=d.first_rating.eq(r).astype(float)
        base[f'last_{r}']=d.last_rating.eq(r).astype(float)
        base[f'second_{r}']=d.second_rating.eq(r).astype(float)
        base[f'penultimate_{r}']=d.penultimate_rating.eq(r).astype(float)
        base[f'count_{r}']=np.log1p(d[f'count_{r}'])
    for name in ('n_actions','first_answer_s','last_answer_s','total_answer_s',
                 'median_answer_s','duration_hours'):
        base[f'log_{name}']=np.log1p(d[name].clip(lower=0))
    # A learning-day timestamp is available before future review. A linear
    # trend can be extrapolated to subsequent months, unlike month dummies.
    base['study_day']=d.study_day_num.astype(float)
    # Allow the first grade to interact with the amount of same-day practice.
    for r in (1,2,3):
        base[f'first_{r}_x_log_actions']=base[f'first_{r}']*base['log_n_actions']
    plan=pd.DataFrame({'log_scheduled_interval':np.log1p(d.firstday_plan_days.clip(lower=0)),
                       'plan_is_short':d.plan_is_short.astype(float)},index=d.index)
    rules=pd.DataFrame(index=d.index)
    for c in ('平仮名のみ','片仮名のみ','漢字のみ','漢字+仮名'):
        rules[f'script_{c}']=d.script.eq(c).astype(float)
    for c in ('1 kana','2 kana','3+ kana'):
        rules[f'kanji_reading_{c}']=d.kanji_group.eq(c).astype(float)
    for c in ('Q1','Q2','Q3','Q4'):
        rules[f'mandarin_similarity_{c}']=d.sim_group.eq(c).astype(float)
    for c in ('音読一致','訓読語幹一致','両方一致','辞書に完全一致せず'):
        rules[f'reading_type_{c}']=d.reading_type.eq(c).astype(float)
    rules['similarity_known']=d.score.notna().astype(float)
    rules['similarity_value']=d.score.fillna(0).astype(float)
    rules['word_length']=d.n_chars.astype(float)
    rules['reading_length']=d.n_reading.astype(float)
    rules['kanji_count']=d.kanji.astype(float)
    # Allow the rule effect to depend on the initial rating: e.g. a two-kana
    # reading may matter differently when initially rated Again or Good.
    core=[c for c in rules if c.startswith(('script_','kanji_reading_',
                                             'mandarin_similarity_'))]
    interactions=pd.DataFrame({f'{name}_x_first_{r}':rules[name]*base[f'first_{r}']
                               for name in core for r in (1,2,3)},index=d.index)
    return base,plan,rules,interactions


def design(train,test):
    mu=train.mean(axis=0).to_numpy();sd=train.std(axis=0,ddof=0).to_numpy(copy=True)
    sd[sd<1e-8]=1
    x=(train.to_numpy(dtype=float)-mu)/sd
    z=(test.to_numpy(dtype=float)-mu)/sd
    return np.column_stack([np.ones(len(x)),x]),np.column_stack([np.ones(len(z)),z])


def predict(x,b,t):
    s=np.exp(np.clip(x@b,-20,20))
    return np.clip((1+FACTOR*np.asarray(t)/s)**(-ALPHA),1e-12,1-1e-12)


def train_model(x,t,y,penalty):
    def loss(b):
        z=np.log(FACTOR*t)-np.clip(x@b,-20,20)
        logp=-ALPHA*np.logaddexp(0,z);p=np.exp(logp)
        loss=-np.sum(y*logp+(1-y)*np.log(-np.expm1(logp))) + penalty*np.dot(b[1:],b[1:])/2
        sc=ALPHA*expit(z)*(y-p)/(1-p)
        penalty_grad=np.r_[0.,penalty*b[1:]]
        return loss,-x.T@sc+penalty_grad
    result=minimize(loss,np.zeros(x.shape[1]),method='L-BFGS-B',jac=True,
                    options={'maxiter':1500,'ftol':1e-12,'gtol':1e-6})
    if not result.success:
        raise RuntimeError(f'Model failed: {result.message}')
    return result.x


def logloss(y,p):
    return float(-np.mean(y*np.log(p)+(1-y)*np.log1p(-p)))


def auc(y,p):
    # Weighted rank statistic with exact handling of ties.
    order=np.argsort(p,kind='mergesort');ys=np.asarray(y)[order];ps=np.asarray(p)[order]
    starts=np.r_[0,1+np.flatnonzero(ps[1:]!=ps[:-1])]
    pos=np.add.reduceat(ys,starts);neg=np.add.reduceat(1-ys,starts)
    return float(np.sum(pos*(np.cumsum(neg)-.5*neg))/(pos.sum()*neg.sum()))


def metric(y,p):
    return {'log_loss':logloss(y,p),'auc':auc(y,p),'brier':float(np.mean((y-p)**2)),
            'observed_pass_rate':float(np.mean(y)),'mean_prediction':float(np.mean(p))}


def tune(matrix,data,subtrain,validation):
    x,z=design(matrix.loc[subtrain],matrix.loc[validation]);yt=data.loc[subtrain,'recall'].to_numpy();tt=data.loc[subtrain,'t_days'].to_numpy();yv=data.loc[validation,'recall'].to_numpy();tv=data.loc[validation,'t_days'].to_numpy();values=[]
    for penalty in LAMBDAS:
        b=train_model(x,tt,yt,penalty);values.append((logloss(yv,predict(z,b,tv)),penalty))
    return min(values)


def weighted_auc(y,p,weights):
    order=np.argsort(p,kind='mergesort');ys=y[order];ps=p[order];ws=weights[order]
    starts=np.r_[0,1+np.flatnonzero(ps[1:]!=ps[:-1])]
    pos=np.add.reduceat(ws*ys,starts);neg=np.add.reduceat(ws*(1-ys),starts)
    return np.sum(pos*(np.cumsum(neg)-.5*neg))/(pos.sum()*neg.sum())


def paired_bootstrap(out,reference,alternative,reps=2000):
    rng=np.random.default_rng(20261116);n=len(out);y=out.recall.to_numpy(dtype=float)
    p=out[reference].to_numpy();q=out[alternative].to_numpy()
    loss_p=-(y*np.log(p)+(1-y)*np.log1p(-p));loss_q=-(y*np.log(q)+(1-y)*np.log1p(-q))
    fold_days=[]
    for _,part in out.groupby('fold',sort=True):
        positions=part.index.to_numpy();codes,days=pd.factorize(part.first_date)
        fold_days.append((positions,codes,len(days)))
    diffs=[]
    for _ in range(reps):
        w=np.zeros(n)
        for pos,codes,ndays in fold_days:
            cnt=np.bincount(rng.integers(0,ndays,ndays),minlength=ndays);w[pos]=cnt[codes]
        ll=np.average(loss_p-loss_q,weights=w)
        ad=weighted_auc(y,q,w)-weighted_auc(y,p,w)
        diffs.append((ll,ad))
    return {'bootstrap_replicates':reps,'logloss_reduction_95':np.quantile(diffs,[.025,.975],axis=0)[:,0].tolist(),
            'auc_gain_95':np.quantile(diffs,[.025,.975],axis=0)[:,1].tolist(),
            'interpretation':'Paired test-day resampling within folds; fitted models are not refit.'}


def main():
    global ALPHA, FACTOR
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input',type=Path,default=INPUT);parser.add_argument('--output',type=Path,default=OUTPUT)
    parser.add_argument('--predictions',type=Path,default=PREDICTIONS);parser.add_argument('--bootstrap',type=int,default=2000)
    parser.add_argument('--decay',type=float,default=ALPHA)
    parser.add_argument('--ratings-only',action='store_true',help='Exclude response times, session duration, and calendar trend from the feedback baseline.')
    args=parser.parse_args();ALPHA=args.decay
    if ALPHA<=0: raise ValueError('Decay must be positive.')
    FACTOR=.9**(-1/ALPHA)-1
    data=pd.read_csv(args.input).reset_index(drop=True)
    assert data.first_grade.isin([1,2,3]).all() and data.observed.all() and data.hours_last.ge(12).all()
    base,plan,rules,interactions=features(data)
    if args.ratings_only:
        base=base.drop(columns=['log_first_answer_s','log_last_answer_s','log_total_answer_s',
                                'log_median_answer_s','log_duration_hours','study_day'])
    configs={'feedback':base,
             'feedback_rules':pd.concat([base,rules],axis=1),
             'feedback_rules_interactions':pd.concat([base,rules,interactions],axis=1),
             'feedback_and_plan':pd.concat([base,plan],axis=1),
             'feedback_plan_rules':pd.concat([base,plan,rules],axis=1)}
    chunks=[];fold_stats=[]
    for fold,(start,end,inner_end) in enumerate(FOLDS,1):
        outer_cutoff=pd.Timestamp(start,tz='Asia/Shanghai').timestamp()*1000
        inner_start=(pd.Timestamp(inner_end)+pd.Timedelta(days=1)).strftime('%Y-%m-%d')
        inner_cutoff=pd.Timestamp(inner_start,tz='Asia/Shanghai').timestamp()*1000
        # The outcome, not merely the card's initial learning, must have
        # occurred before the model-training or validation cutoff.
        train=data.first_date.lt(start)&data.next_id.lt(outer_cutoff)
        test=data.first_date.between(start,end)
        subtrain=data.first_date.le(inner_end)&data.next_id.lt(inner_cutoff)
        validation=data.first_date.gt(inner_end)&data.first_date.lt(start)&data.next_id.lt(outer_cutoff)
        out=data.loc[test,['cid','first_date','first_grade','recall','t_days','script','kana_group','kanji_group','sim_group']].copy();out['fold']=fold
        details={'fold':fold,'train_n':int(train.sum()),'test_n':int(test.sum()),'test_dates':[start,end],'inner_validation_n':int(validation.sum()),'models':{}}
        for name,frame in configs.items():
            val_loss,lam=tune(frame,data,subtrain,validation);x,z=design(frame.loc[train],frame.loc[test]);b=train_model(x,data.loc[train,'t_days'].to_numpy(),data.loc[train,'recall'].to_numpy(),lam);p=predict(z,b,data.loc[test,'t_days'].to_numpy());out[name]=p
            details['models'][name]={'penalty':lam,'inner_log_loss':val_loss,**metric(data.loc[test,'recall'].to_numpy(),p)}
        chunks.append(out);fold_stats.append(details)
    oof=pd.concat(chunks,ignore_index=True);results={name:metric(oof.recall.to_numpy(),oof[name].to_numpy()) for name in configs}
    comps={}
    for ref,alt in [('feedback','feedback_rules'),('feedback','feedback_rules_interactions'),('feedback_and_plan','feedback_plan_rules')]:
        dloss=results[ref]['log_loss']-results[alt]['log_loss'];dauc=results[alt]['auc']-results[ref]['auc']
        comps[f'{ref}__{alt}']={'log_loss_reduction':dloss,'relative_log_loss_reduction':dloss/results[ref]['log_loss'],
                                'auc_gain':dauc,**paired_bootstrap(oof,ref,alt,args.bootstrap)}
    summary={'study_day_rollover_hour':5,'min_hours_since_last_same_day_answer':12,'cohort_first_date_through':'2026-08-31',
             'initial_ratings_included':[1,2,3],'ratings_only':args.ratings_only,'model_forgetting_curve_decay':ALPHA,'population_n':len(data),'out_of_fold_n':len(oof),
             'out_of_fold_by_grade':{str(k):int(v) for k,v in oof.groupby('first_grade').size().items()},
             'temporal_training_guard':'First cross-day outcome must occur before training or tuning cutoff.',
             'metrics':results,'comparisons':comps,'folds':fold_stats,
             'limitations':['Initial Easy cards excluded because their first cross-day outcomes are heavily censored.',
                            'Outcome is first cross-day rating Again versus other buttons; 12-hour minimum from last first-day answer.',
                            'Elapsed time is supplied to both models at evaluation; it is not known at initial learning.',
                            'Mandarin similarity and reading tags are proxies computed from current card fields.',
                            'Bootstrap resamples study days in test folds without refitting training models.']}
    args.output.write_text(json.dumps(summary,ensure_ascii=False,indent=2)+'\n',encoding='utf-8');oof.to_csv(args.predictions,index=False,float_format='%.10f');print(json.dumps(summary,ensure_ascii=False,indent=2))

if __name__=='__main__':main()
