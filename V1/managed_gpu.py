"""One isolated nightly pair of GPU experiments, with a fixed baseline."""
import datetime as dt
import json
from supervisor import HOME, GPU, resources, api


def main():
    plan = api.assignment()
    day = api.TODAY
    folder = HOME/'nightly'/day
    folder.mkdir(parents=True,exist_ok=True)
    manifest = folder/'study.json'
    if manifest.exists():
        record = json.loads(manifest.read_text())
    else:
        seed = dt.date.fromisoformat(day).toordinal()
        record = dict(date=day,challenger=plan.get('gpu',GPU[seed%len(GPU)]),
                      seeds=[seed,seed+10000],attempts=0)
    if record.get('complete'):
        return
    if record['attempts']>=2:
        raise RuntimeError('GPU study retry budget exhausted')
    available = resources()
    if available.get('free_mib',0)<2400 or available.get('busy_pct',100)>50:
        print('GPU unavailable or busy, defer')
        return
    record['attempts'] += 1
    api.save(manifest,record)
    import dispatch
    with dispatch.measure(api.HERE,'nightly','gpu_job'):
        train_pair(plan,folder,record,manifest)


def train_pair(plan,folder,record,manifest):
    import architecture_study as train
    import architecture_eval as evaluate
    challenger = record['challenger']
    if challenger not in GPU:
        raise ValueError('Unknown challenger')
    device = train.gpu.require_gpu()['gpu']
    train.torch.set_num_threads(min(3,plan.get('workers',2)))
    frames,days = train.load_market()
    if sum(d.date.iloc[-1]==days[-1] for d in frames.values())<.95*len(frames):
        raise RuntimeError('Incomplete close')
    record['asof'] = days[-1]
    api.save(manifest,record)
    sets = [s for d in frames.values() if (s:=train.training_blocks(d,days,240)) is not None]
    blocks = [train.torch.from_numpy(train.np.concatenate(a)).cuda() for a in zip(*sets)]
    blocks[2] = blocks[2].float()
    for seed in record['seeds']:
        dest = folder/str(seed)
        dest.mkdir(exist_ok=True)
        for name in ['transformer60',challenger]:
            train.train(seed,name,blocks,device,dest)
    del frames,sets,blocks
    evaluate.main(folder,challenger,record['seeds'])
    record['complete'] = True
    api.save(manifest,record)


if __name__=='__main__':
    import dispatch
    with dispatch.worker(api.HERE) as acquired:
        if acquired:
            main()
