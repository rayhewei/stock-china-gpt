"""Retire incomplete plans when a new close invalidates their frozen evidence."""
import json
from uuid import uuid4


def current(api,path,state):
    if not state or state.get('complete'):
        return state
    old = state.get('snapshot') or json.loads(state.get('metrics',{}).get('summary.json','{}'))
    old_date = old.get('asof') or state.get('results',{}).get('asof')
    if not old_date:
        return state
    summary = json.loads((api.HERE/'out'/'summary.json').read_text(encoding='utf8'))
    if summary['asof']==old_date:
        return state
    if summary['asof']<old_date or not summary['total'] or summary['coverage']<.95*summary['total']:
        raise RuntimeError('Refusing incomplete or older replacement snapshot')
    archive = path.parent/'superseded'
    archive.mkdir(exist_ok=True)
    path.rename(archive/(path.stem+'-'+uuid4().hex+'.json'))
    return {}
