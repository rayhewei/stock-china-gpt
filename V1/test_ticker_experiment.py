"""Offline, single-ticker checks for CPU model selection and chronological replay."""
import json
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

import run
import ticker_experiment as exp


def volume_score(family,x,y,future,variant):
    score = np.where(future[:,-2]>1.5,.85,.10)
    return score if variant==0 else 1-score


class TickerExperimentTests(unittest.TestCase):
    def setUp(self):
        self.days = pd.bdate_range('2019-01-01','2026-12-31').strftime('%Y-%m-%d')
        self.bars = pd.DataFrame(dict(date=self.days,open=10.,close=10.,high=10.1,
                                      low=9.9,volume=100.))
        spikes = np.arange(len(self.days)-1,25,-17)
        self.bars.loc[spikes,'volume'] = 2000.
        self.bars.loc[spikes[1:]+2,'high'] = 12.

    def test_matches_strict_executable_v1_outcomes_and_spacing(self):
        for horizon in (5,10):
            d = self.bars.iloc[:100].drop(index=[7,26,49]).reset_index(drop=True)
            d.loc[3,['high','low']] = 10.
            d.loc[4,'high'] = 11.5 if horizon==10 else 11.
            d.loc[11,'volume'] = 0
            d.loc[11,'high'] = 15.
            calendar = self.days[:100]
            ix = calendar.get_indexer(d.date)
            y = exp.targets(d,calendar,horizon)
            flags = pd.Series(True,index=d.index)
            # "union" is V1's diagnostic stream prior to overlap suppression.
            for method in ('union','base'):
                rows = list(run.evaluate_masks('A',d,calendar,{method:flags},horizon))
                keep = flags.to_numpy() if method=='union' else exp._calls(ix,flags.to_numpy(),horizon)
                self.assertEqual(d.loc[keep,'date'].tolist(),[r['date'] for r in rows])
                self.assertEqual(y[keep & (ix+horizon<len(calendar))].tolist(),
                                 [r['hit'] for r in rows if 'hit' in r])

    @patch('ticker_models.fit_predict',side_effect=volume_score)
    def test_preserves_train_calibration_and_selection_on_test_mutation(self,fit):
        for h in (5,10):
            result = exp.evaluate(self.bars,self.days,h,['logistic'])
            self.assertEqual(result['selected'],'logistic')
            model = result['families']['logistic']
            self.assertEqual(model['variant'],0)
            self.assertEqual(len(model['trials']),2)
            self.assertTrue(model['signal'])
            self.assertEqual(model['pending'],1)
            self.assertEqual(model['historical']['precision'],1.)
            self.assertTrue(model['rolling']['passes_sample_screen'])
            self.assertTrue(result['research_only'])
            json.dumps(result,allow_nan=False)
            d = self.bars.copy()
            d.loc[d.date>='2026-01-01','high'] = 10.1
            changed = exp.evaluate(d,self.days,h,['logistic'])
            self.assertEqual(changed['selected'],result['selected'])
            rerun = changed['families']['logistic']
            self.assertEqual(model['trials'],rerun['trials'])
            self.assertEqual(model['threshold'],rerun['threshold'])
            self.assertEqual(rerun['historical']['wins'],0)
            self.assertFalse(rerun['rolling']['passes_sample_screen'])
            self.assertEqual(fit.call_args.args[1].shape[1],60)

    def test_label_purge_at_all_boundaries_and_pre_ipo_fallback(self):
        for first in ('2019-01-01','2023-02-01'):
            d = self.bars[self.bars.date>=first]
            ix = self.days.get_indexer(d.date)
            x = exp._features(d)
            self.assertTrue(np.isnan(x[:24]).any(axis=1).all())
            np.testing.assert_allclose(x[:-7],exp._features(d.iloc[:-7]),equal_nan=True)
            for h in (5,10):
                train,cal,val,test,meta = exp._split(self.days,ix,np.isfinite(x).all(axis=1),h)
                self.assertEqual(meta['mode'],'fixed' if first<'2023' else 'short_ipo')
                for left,right in [(train,cal),(cal,val),(val,test)]:
                    self.assertLess(ix[left].max()+h,ix[right].min())

    def test_rolling_history_keeps_misses_and_excludes_pending_calls(self):
        days = pd.bdate_range('2026-01-01','2027-03-01').strftime('%Y-%m-%d')
        ix = np.arange(len(days))
        y = np.zeros(len(ix),dtype=int)
        scores = np.zeros(len(ix))
        scores[[0,-80,-60,-40,-20,-2,-1]] = .9
        y[[-60,-40,-20]] = 1
        def replay():
            return exp._replay(dict(threshold=.7),scores,days,ix,y,ix>=0,10)
        result = replay()
        self.assertEqual(result['historical']['n'],5)
        self.assertEqual(result['rolling']['n'],4)
        self.assertFalse(result['rolling']['passes_sample_screen'])
        self.assertEqual(result['pending'],1)
        self.assertEqual(result['abstention'],'overlap')
        scores[-80] = 0.
        self.assertTrue(replay()['rolling']['passes_sample_screen'])
        scores[-60] = 0.
        self.assertFalse(replay()['rolling']['passes_sample_screen'])

    @patch('ticker_models.fit_predict',side_effect=volume_score)
    def test_never_signal_for_stale_bar_or_insufficient_history(self,fit):
        r = exp.evaluate(self.bars.iloc[-80:],self.days,5,['temporal'])
        self.assertEqual(r['status'],'insufficient_history')
        self.assertIsNone(r['selected'])
        fit.assert_not_called()
        r = exp.evaluate(self.bars.iloc[:-1],self.days,5,['temporal'],variants=(0,))
        model = r['families']['temporal']
        self.assertFalse(model['signal'])
        self.assertIsNone(model['score'])
        self.assertEqual(model['abstention'],'missing_latest_features')

    def test_optional_library_errors_do_not_disable_other_models(self):
        def selective(family,*args,**kw):
            if family=='catboost':
                raise ImportError('missing optional CPU runtime')
            if family=='xgboost':
                return np.array([np.nan])
            return volume_score(family,*args,**kw)
        with patch('ticker_models.fit_predict',side_effect=selective):
            r = exp.evaluate(self.bars,self.days,10,['catboost','xgboost','temporal'])
            self.assertEqual(r['selected'],'temporal')
            self.assertEqual(set(r['errors']),{'catboost','xgboost'})
            self.assertFalse(r['families']['catboost']['signal'])
            self.assertEqual(exp.evaluate(self.bars,self.days,10,['catboost'])['status'],'error')
            json.dumps(r,allow_nan=False)

    def test_unsupported_or_bad_input_fails_closed(self):
        with patch('ticker_models.fit_predict',side_effect=lambda f,x,y,v,variant:np.full(len(v),.9)):
            r = exp.evaluate(self.bars,self.days,5,['logistic'])
            self.assertEqual(r['status'],'no_supported_model')
            self.assertFalse(r['families']['logistic']['signal'])
        with self.assertRaises(ValueError):
            exp.evaluate(self.bars,self.days,5,['unknown'])
        with self.assertRaises(ValueError):
            exp.evaluate(self.bars.iloc[::-1],self.days,5,['logistic'])
        with self.assertRaises(ValueError):
            exp.evaluate(self.bars,self.days,5,['temporal'],variants=(2,))
        with self.assertRaises(ValueError):
            exp.evaluate(self.bars,self.days[:-1],5,['temporal'])
