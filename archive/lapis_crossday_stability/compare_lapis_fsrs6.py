#!/usr/bin/env python3
"""Forward-test official FSRS-6 against matched Lapis predictions.

Requires fsrs-rs-python, numpy, pandas, and scipy. Uses frozen local snapshot
files; it never opens or modifies the original Anki collection. Training labels
must have occurred before each test window begins. FSRS uses 05:00 Anki study-day
integer intervals; a continuous-hours alternative is reported for sensitivity.
"""
from __future__ import annotations
import argparse
import json
import time
from pathlib import Path
import numpy as np
import pandas as pd
from fsrs_rs_python import DEFAULT_PARAMETERS, FSRS, FSRSItem, FSRSReview
from scipy.optimize import minimize
from scipy.special import expit
from evaluate_lapis_rule_prediction import metric, paired_bootstrap, features, design, LAMBDAS

ROOT=Path(__file__).resolve().parents[2]
HIST=ROOT/'output/lapis_fsrs6_replay_input.json'
COHORT=ROOT/'output/lapis_rule_prediction_5am_data.csv'
PRED=ROOT/'output/lapis_rule_prediction_oof_ratings_only_decay_fsrs6_default.csv'
OUT=ROOT/'output/lapis_fsrs6_comparison_metrics.json'
OUT_PRED=ROOT/'output/lapis_fsrs6_comparison_oof.csv'


def study_day(millis):
    # Asia/Shanghai has UTC+8 during this dataset. Subtract the 05:00 rollover.
    return (int(millis)//1000 + 3*3600)//86400


def prefix_events(logs,limit):
    return [v for v in logs if v[0]<limit]


def as_reviews(logs):
    reviews=[];previous=None
    for rid,rating,_ in logs:
        day=study_day(rid);delta=0 if previous is None else day-previous
        if delta<0: raise ValueError('Non-chronological history')
        reviews.append(FSRSReview(rating,delta));previous=day
    return reviews


def train_items_matched(data,cards,limit):
    eligible=data[(data.first_date < pd.Timestamp(limit,unit='ms',tz='UTC').tz_convert('Asia/Shanghai').strftime('%Y-%m-%d')) & (data.next_id<limit)]
    pairs=[]
    for row in eligible.itertuples(index=False):
        logs=prefix_events(cards[str(row.cid)],int(row.next_id)+1)
        if not logs or logs[-1][0]!=int(row.next_id): raise ValueError('Missing matched target')
        rev=as_reviews(logs)
        if len(logs)<2 or study_day(logs[-1][0])<=study_day(logs[-2][0]):
            raise ValueError('Matched target is not cross-day')
        pairs.append((int(row.next_id),row.cid,FSRSItem(rev)))
    pairs.sort(key=lambda x:x[0]);return [x[2] for x in pairs],[int(x[1]) for x in pairs]


def train_items_all(cards,limit):
    pairs=[]
    for cid,original in cards.items():
        logs=prefix_events(original,limit)
        if len(logs)<2:continue
        reviews=[];previous=None
        for rid,rating,_ in logs:
            day=study_day(rid);delta=0 if previous is None else day-previous
            reviews.append(FSRSReview(rating,delta));previous=day
            if len(reviews)>=2 and delta>0:
                pairs.append((rid,int(cid),FSRSItem(reviews.copy())))
    pairs.sort(key=lambda x:x[0]);return [x[2] for x in pairs],[x[1] for x in pairs]


def result_predictions(weights,history_items,day_deltas,hours):
    fsrs=FSRS(weights);states=fsrs.memory_state_batch(history_items)
    stability=np.array([state.stability for state in states],dtype=float)
    decay=float(weights[20]);factor=.9**(-1/decay)-1
    def calc(elapsed): return np.clip((1+factor*elapsed/stability)**(-decay),1e-12,1-1e-12)
    return calc(day_deltas),calc(hours/24),stability


def history_inputs(rows,cards):
    histories=[];deltas=[]
    for r in rows.itertuples(index=False):
        seq=cards[str(r.cid)];target=int(r.next_id)
        j=next((i for i,x in enumerate(seq) if x[0]==target),None)
        if j is None or j==0: raise ValueError('Target history missing')
        history=seq[:j];target_event=seq[j]
        assert target_event[1]==int(r.next_grade) and study_day(history[-1][0])<study_day(target)
        assert len(history)==int(r.n_actions) and history[0][1]==int(r.first_grade)
        assert abs((target-history[-1][0])/3600000-float(r.hours_last))<1e-5
        histories.append(FSRSItem(as_reviews(history)))
        deltas.append(study_day(target)-study_day(history[-1][0]))
    return histories,np.asarray(deltas,dtype=float)


def fit_correction(x,base_s,delta,y,alpha,penalty):
    factor=.9**(-1/alpha)-1
    def objective(b):
        z=np.log(factor*delta/base_s)-np.clip(x@b,-20,20)
        lr=-alpha*np.logaddexp(0,z);p=np.exp(lr)
        loss=-(y*lr+(1-y)*np.log(-np.expm1(lr))).sum()+penalty*np.dot(b[1:],b[1:])/2
        score=alpha*expit(z)*(y-p)/(1-p)
        return loss,-x.T@score+np.r_[0.,penalty*b[1:]]
    fit=minimize(objective,np.zeros(x.shape[1]),method='L-BFGS-B',jac=True,
                 options={'maxiter':1500,'ftol':1e-12,'gtol':1e-6})
    if not fit.success: raise RuntimeError(fit.message)
    return fit.x


def correction_probability(x,b,base_s,delta,alpha):
    s=base_s*np.exp(np.clip(x@b,-20,20));factor=.9**(-1/alpha)-1
    return np.clip((1+factor*delta/s)**(-alpha),1e-12,1-1e-12)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--histories',type=Path,default=HIST);parser.add_argument('--cohort',type=Path,default=COHORT)
    parser.add_argument('--predictions',type=Path,default=PRED);parser.add_argument('--output',type=Path,default=OUT)
    parser.add_argument('--out-predictions',type=Path,default=OUT_PRED);parser.add_argument('--bootstrap',type=int,default=2000)
    args=parser.parse_args();snapshot=json.loads(args.histories.read_text());cards=snapshot['cards'];current=snapshot['current_parameters'];data=pd.read_csv(args.cohort)
    oof=pd.read_csv(args.predictions);data=data.merge(oof[['cid','fold','feedback','feedback_rules']],on='cid',how='left',validate='one_to_one')
    assert len(current)==21 and len(DEFAULT_PARAMETERS)==21
    _,_,rules,_=features(data)
    out=[];folds=[];starts=['2026-03-01','2026-05-01','2026-07-01']
    for fold,start in enumerate(starts,1):
        started=time.time();cutoff=int(pd.Timestamp(start,tz='Asia/Shanghai').timestamp()*1000)
        matched,matched_ids=train_items_matched(data,cards,cutoff)
        all_items,all_ids=train_items_all(cards,cutoff)
        print(f'fold {fold}: matched {len(matched)}; all history {len(all_items)}',flush=True)
        assert len(matched)>400 and len(all_items)>=len(matched)
        estimator=FSRS(DEFAULT_PARAMETERS)
        w_matched=estimator.compute_parameters(matched,card_ids=matched_ids,enable_short_term=True,num_relearning_steps=1)
        w_all=estimator.compute_parameters(all_items,card_ids=all_ids,enable_short_term=True,num_relearning_steps=1)
        trainmask=data.first_date.lt(start)&data.next_id.lt(cutoff)
        testmask=data.fold.eq(fold); test=data[testmask].copy()
        histories,deltas=history_inputs(test,cards);hours=test.hours_last.to_numpy(dtype=float)
        # Choose rule-correction strength using a strictly earlier nested split.
        inner_ends=['2025-12-31','2026-02-28','2026-04-30']
        inner_end=inner_ends[fold-1]
        inner_start=(pd.Timestamp(inner_end)+pd.Timedelta(days=1)).strftime('%Y-%m-%d')
        inner_cutoff=int(pd.Timestamp(inner_start,tz='Asia/Shanghai').timestamp()*1000)
        inner_train=data.first_date.le(inner_end)&data.next_id.lt(inner_cutoff)
        inner_val=data.first_date.gt(inner_end)&data.first_date.lt(start)&data.next_id.lt(cutoff)
        inner_items,inner_ids=train_items_matched(data,cards,inner_cutoff)
        w_inner=estimator.compute_parameters(inner_items,card_ids=inner_ids,enable_short_term=True,num_relearning_steps=1)
        itr=data[inner_train];ival=data[inner_val]
        itr_hist,itr_delta=history_inputs(itr,cards);ival_hist,ival_delta=history_inputs(ival,cards)
        _,_,itr_s=result_predictions(w_inner,itr_hist,itr_delta,itr.hours_last.to_numpy())
        _,_,ival_s=result_predictions(w_inner,ival_hist,ival_delta,ival.hours_last.to_numpy())
        inner_x,inner_z=design(rules.loc[inner_train],rules.loc[inner_val]);scores=[]
        for penalty in LAMBDAS:
            b=fit_correction(inner_x,itr_s,itr_delta,itr.recall.to_numpy(),w_inner[20],penalty)
            p=correction_probability(inner_z,b,ival_s,ival_delta,w_inner[20]);yy=ival.recall.to_numpy()
            scores.append((-np.mean(yy*np.log(p)+(1-yy)*np.log1p(-p)),penalty))
        inner_loss,rule_penalty=min(scores)
        train=data[trainmask];train_hist,train_delta=history_inputs(train,cards)
        _,_,train_s=result_predictions(w_matched,train_hist,train_delta,train.hours_last.to_numpy())
        tx,vx=design(rules.loc[trainmask],rules.loc[testmask])
        _,_,test_s=result_predictions(w_matched,histories,deltas,hours)
        rule_beta=fit_correction(tx,train_s,train_delta,train.recall.to_numpy(),w_matched[20],rule_penalty)
        test['fsrs6_matched_rules']=correction_probability(vx,rule_beta,test_s,deltas,w_matched[20])
        bias=fit_correction(np.ones((len(train),1)),train_s,train_delta,train.recall.to_numpy(),w_matched[20],0.)
        test['fsrs6_matched_calibrated']=correction_probability(np.ones((len(test),1)),bias,test_s,deltas,w_matched[20])
        variants={'fsrs6_default':DEFAULT_PARAMETERS,'fsrs6_trained_matched':w_matched,
                  'fsrs6_trained_all_past':w_all,'fsrs6_current_retrospective':current}
        for name,w in variants.items():
            day,hour,stability=result_predictions(w,histories,deltas,hours)
            test[name]=day;test[name+'_continuous_time']=hour;test[name+'_stability']=stability
        # A one-item native evaluation has no recency-weighting ambiguity.
        # Check the state replay and recall formula directly against fsrs-rs.
        native=FSRS(w_matched);errors=[]
        for r in test.head(10).itertuples(index=False):
            seq=cards[str(r.cid)];j=next(i for i,e in enumerate(seq) if e[0]==int(r.next_id))
            native_loss=native.evaluate([FSRSItem(as_reviews(seq[:j+1]))]).log_loss
            p=r.fsrs6_trained_matched; manual_loss=-np.log(p if r.recall==1 else 1-p)
            errors.append(abs(native_loss-manual_loss))
        native_max_error=max(errors)
        if native_max_error>1e-5: raise ValueError('Native FSRS prediction mismatch')
        keep=['cid','fold','first_date','first_grade','recall','hours_last','feedback','feedback_rules']
        keep += [c for c in test.columns if c.startswith('fsrs6_')]
        out.append(test[keep]);folds.append({'fold':fold,'test_start':start,'test_n':len(test),
            'train_matched_items':len(matched),'train_all_items':len(all_items),
            'matched_parameters':[float(x) for x in w_matched],'all_parameters':[float(x) for x in w_all],
            'rules_penalty':rule_penalty,'rules_inner_validation_n':len(ival),'rules_inner_logloss':float(inner_loss),
            'native_single_item_max_logloss_difference':native_max_error,
            'seconds':time.time()-started})
        print(f'fold {fold} done in {time.time()-started:.1f}s',flush=True)
    pred=pd.concat(out,ignore_index=True); assert len(pred)==len(oof) and pred.cid.nunique()==len(pred)
    models=['feedback','feedback_rules','fsrs6_matched_calibrated','fsrs6_matched_rules','fsrs6_default','fsrs6_trained_matched','fsrs6_trained_all_past',
            'fsrs6_current_retrospective','fsrs6_default_continuous_time','fsrs6_trained_matched_continuous_time',
            'fsrs6_trained_all_past_continuous_time','fsrs6_current_retrospective_continuous_time']
    metrics={m:metric(pred.recall.to_numpy(),pred[m].to_numpy()) for m in models};comparisons={}
    for reference,alternative in [('fsrs6_matched_calibrated','fsrs6_matched_rules'),('fsrs6_trained_matched','fsrs6_matched_rules'),('fsrs6_trained_matched','feedback'),('fsrs6_trained_matched','feedback_rules'),
                                  ('fsrs6_trained_all_past','feedback'),('fsrs6_trained_all_past','feedback_rules'),
                                  ('fsrs6_default','feedback_rules'),
                                  ('fsrs6_trained_matched_continuous_time','feedback_rules')]:
        r=metrics[reference];a=metrics[alternative]
        comparisons[f'{reference}__{alternative}']={'logloss_reduction':r['log_loss']-a['log_loss'],
          'auc_gain':a['auc']-r['auc'],**paired_bootstrap(pred,reference,alternative,args.bootstrap)}
    for f in folds:
        part=pred[pred.fold==f['fold']];f['metrics']={m:metric(part.recall.to_numpy(),part[m].to_numpy()) for m in models}
    result={'n':len(pred),'outcome_counts':{str(k):int(v) for k,v in pred.groupby('recall').size().items()},
      'backend':'fsrs-rs-python 0.9.3, FSRS-6, 21 parameters',
      'study_day':'Asia/Shanghai with 05:00 rollover',
      'training':'For each fold, only target review entries before cutoff; matched uses same first-crossday training events as feedback model, all-past also uses later reviews and initial Easy cards.',
      'current_params_warning':'Current preset changed on '+snapshot['preset_modified']+' after all test start dates; retrospective score is not independent.',
      'metrics':metrics,'comparisons':comparisons,'folds':folds}
    args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n');pred.to_csv(args.out_predictions,index=False,float_format='%.10f');print(json.dumps(result,ensure_ascii=False,indent=2),flush=True)

if __name__=='__main__':main()
