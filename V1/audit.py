"""Audit the effect of selecting historical winners only after outcomes mature."""
import pandas as pd


def audit(rows, out):
    completed = rows.sort_values('date')
    records = []
    for (code,method), group in completed.groupby(['code','method']):
        n = wins = 0
        previous = ''
        for row in group.itertuples():
            assert previous <= row.date
            if n and wins/n>.90:
                records.append((code,method,row.date,n,wins,row.hit,row.price_hit))
            previous = row.end
            n += 1
            wins += row.hit
    replay = pd.DataFrame(records,columns=['code','method','date','prior_n','prior_wins','hit','price_hit'])
    replay.to_csv(out/'walk_forward.csv',index=False)
    results = []
    for minimum in (1,3,5,10):
        group = replay[replay.prior_n>=minimum]
        results.append((minimum,len(group),group.hit.sum(),group.hit.mean()))
    frame = pd.DataFrame(results,columns=['min_prior_n','n','wins','precision'])
    frame.to_csv(out/'walk_summary.csv',index=False)
    print(frame)
