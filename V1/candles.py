"""Explicit V1 candle definitions on completed, positive-volume bars.
These are research conventions, including approximate A-share setups.
"""
import numpy as np

PATTERNS = (
    'hammer','inverted_hammer','dragonfly_doji','bullish_marubozu','long_lower_shadow',
    'bullish_engulfing','bullish_harami','piercing_line','tweezer_bottom','bullish_kicker',
    'morning_star','three_white_soldiers','three_inside_up','three_outside_up','rising_three_methods',
    'upper_wick_probe','surge_pullback','midair_consolidation',
)
PREFIX = 'candle:'


def split(source):
    if not source.startswith(PREFIX):
        return None, source
    _, name, score = source.split(':',2)
    if name not in PATTERNS:
        raise ValueError('unknown candle pattern')
    return name, score


def detect(d):
    o,h,l,c = (d[k].round(3) for k in ('open','high','low','close'))
    width = h-l
    body = (c-o).abs()
    top,bottom = np.maximum(o,c),np.minimum(o,c)
    upper,lower = h-top,bottom-l
    up,down = c>o,c<o
    prev = down.shift(1,fill_value=False)
    decline = c.shift(1)<c.shift(6)
    strong = up & (body>=.55*width)
    green = strong & (upper<=.25*width)
    engulf = prev & up & (o<=c.shift()) & (c>=o.shift()) & (body>body.shift())
    inside = prev & up & (o>c.shift()) & (c<o.shift()) & (body<body.shift()*.6)
    small = (body<=.33*width) & (body>=.08*width)
    soldier = green & (o>=o.shift()) & (o<=c.shift()) & (c>c.shift())
    rising = strong.shift(4,fill_value=False) & strong & (c>h.shift(4))
    for k in range(1,4):
        rising &= down.shift(k,fill_value=False) & (h.shift(k)<=h.shift(4)) & (l.shift(k)>=l.shift(4))
    ret = c/c.shift()-1
    v = d.volume
    rules = {
        'hammer': (1, decline & small & (lower>=2*body) & (upper<=.1*width)),
        'inverted_hammer': (1, decline & small & (upper>=2*body) & (lower<=.1*width)),
        'dragonfly_doji': (1, (body<=.08*width) & (upper<=.08*width)),
        'bullish_marubozu': (1, up & (body>=.9*width)),
        'long_lower_shadow': (1, lower>=.65*width),
        'bullish_engulfing': (2, engulf),
        'bullish_harami': (2, inside),
        'piercing_line': (2, prev & up & (o<c.shift()) & (c>(o.shift()+c.shift())/2) & (c<o.shift())),
        'tweezer_bottom': (2, prev & up & ((l-l.shift()).abs()<=.010001)),
        'bullish_kicker': (2, prev & strong & (o>h.shift())),
        'morning_star': (3, down.shift(2,fill_value=False) & (body.shift(2)>=.55*width.shift(2))
                         & (body.shift()<=.3*width.shift()) & (top.shift()<=c.shift(2))
                         & strong & (c>(o.shift(2)+c.shift(2))/2)),
        'three_white_soldiers': (3, green.shift(2,fill_value=False) & soldier.shift(1,fill_value=False) & soldier),
        'three_inside_up': (3, inside.shift(1,fill_value=False) & up & (c>o.shift(2))),
        'three_outside_up': (3, engulf.shift(1,fill_value=False) & up & (c>c.shift())),
        'rising_three_methods': (5, rising),
        'upper_wick_probe': (1, (upper>=.5*width) & (h>h.shift().rolling(20).max())
                             & (c>c.shift(5)) & (v>v.shift().rolling(5).mean())),
        'surge_pullback': (4, (ret.shift(3)>=.095) & (c<c.shift(3)) & (c>o.shift(3)) & (v<v.shift(3))),
        'midair_consolidation': (5, (c.shift(4)>1.1*c.shift(14))
                                 & (h.shift().rolling(4).max()<1.08*l.shift().rolling(4).min())
                                 & (c>h.shift().rolling(4).max()) & (v>v.shift().rolling(4).mean())),
    }
    valid = (width>0) & (v>0)
    return {name:mask & valid.rolling(n).sum().eq(n) for name,(n,mask) in rules.items()}
