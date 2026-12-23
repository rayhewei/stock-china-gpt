"""Sample-size audit of exploratory neural stock-method pairs. No alert authority."""
import json
from pathlib import Path
import pandas as pd
from run import stats
from alert_policy import STANDARD_MIN, sample_gate, method_gate

OUT = Path(__file__).resolve().parent/'out'


def audit(rows):
    mature = rows.loc[rows.hit.notna(),['code','date','method','hit']].copy()
    if mature.duplicated(['code','date','method']).any() or not mature.hit.isin([0,1]).all():
        raise ValueError('Invalid settled calls')
    mature['hit'] = mature.hit.astype(int)
    mature['price_hit'] = 0
    pairs = stats(mature,['method','code']).drop(columns=['price_hits','price_precision'])
    methods = stats(mature,['method'])
    pairs = pairs.join(methods[['dates','lower95']],on='method',rsuffix='_method')
    pairs['sample_gate'] = sample_gate(pairs.wins, pairs.n)
    pairs['method_gate'] = method_gate(pairs.dates_method, pairs.lower95_method)
    pairs['perfect'] = pairs.wins==pairs.n
    return pairs


def main():
    day = json.loads((OUT/'summary.json').read_text())['asof']
    report = dict(asof=day,research_only=True)
    dest = OUT/'neural_audit'
    dest.mkdir(parents=True,exist_ok=True)
    for source in ('generative','financial_transformer','gpu10'):
        folder = OUT/source
        meta = folder/'summary.json'
        if not meta.exists() or json.loads(meta.read_text())['asof']!=day:
            report[source] = dict(status='unavailable')
            continue
        rows = pd.read_csv(folder/'signals.csv',dtype={'hit':'boolean' if source=='gpu10' else 'Float64'})
        pairs = audit(rows)
        pairs.to_csv(dest/(source+'.csv'))
        perfect = pairs[pairs.perfect]
        report[source] = dict(pairs=len(pairs),perfect=len(perfect),
            max_perfect_n=int(perfect.n.max()) if len(perfect) else 0,
            perfect_at_least_ten=int((perfect.n>=STANDARD_MIN).sum()),
            over90_at_least_ten=int((pairs.sample_gate & (pairs.n>=STANDARD_MIN)).sum()),
            perfect_three_to_nine=int((pairs.sample_gate & (pairs.n<STANDARD_MIN)).sum()),
            both_gates=int((pairs.sample_gate & pairs.method_gate).sum()))
    (dest/'summary.json').write_text(json.dumps(report,indent=2))
    print(report)


if __name__=='__main__':
    main()
