"""Market data shared by training and portable inference."""
from pathlib import Path
import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
LENGTH = 24
WIDTH = 32
CUTOFF = '2025-01-01'
TEST = '2026-01-01'
BINS = ([-.07,-.035,-.015,-.005,.005,.015,.035,.07],
        [.015,.025,.04,.065,.1],[-.5,-.15,.15,.5])
SIZES = tuple(len(x)+1 for x in BINS)


def features(d):
    o,h,l,c,v = (d[k].to_numpy(float) for k in ['open','high','low','close','volume'])
    prev = np.r_[c[0],c[:-1]]
    logv = np.log1p(v)
    vol = logv-np.r_[logv[0],logv[:-1]]
    r = c/prev-1
    spread = (h-l)/prev
    x = np.column_stack([r*25,spread*15,vol*2,(o/prev-1)*40,(c/o-1)*25,
                         (c-l)/np.maximum(h-l,.001)-.5,(h-np.maximum(o,c))/prev*50,
                         (np.minimum(o,c)-l)/prev*50])
    tokens = np.column_stack([np.searchsorted(b,a) for b,a in zip(BINS,(r,spread,vol))])
    return np.clip(x,-5,5).astype('float32'),tokens


def load_market():
    root = HERE.parent
    codes = (root/'StockTicker.txt').read_text(encoding='utf-8-sig').split()
    frames = {code:pd.read_csv(root/'StockData'/(code+'.csv')) for code in codes}
    calendar = pd.Index(sorted(set().union(*(set(d.date) for d in frames.values()))))
    return frames,calendar


def targets(d,calendar,horizon=5):
    factor = {5:110,10:115}[horizon]
    p = d.set_index('date').reindex(calendar)
    entry = (p.open*1000).round().shift(-1)
    tradable = ((p.high>p.low)&(p.volume>0)).shift(-1,fill_value=False)
    peak = (p.high.where(p.volume>0)*1000).round().rolling(horizon-1,min_periods=1).max().shift(-horizon)
    return (tradable & (100*peak>factor*entry)).to_numpy()[calendar.get_indexer(d.date)]


def training_blocks(d,calendar,length=LENGTH,horizon=5):
    # Never compute a training label from a bar in the validation or test period.
    train = calendar[calendar<CUTOFF]
    d = d[d.date<CUTOFF]
    if len(d)<length+1:
        return
    x,t = features(d)
    y = targets(d,train,horizon)
    valid = (train.get_indexer(d.date)+horizon<len(train)) & (d.volume.to_numpy()>0)
    n = ((len(d)-1)//length)*length
    return tuple(a[:n].reshape((-1,length)+a.shape[1:]) for a in (x,t[1:],y,valid))
