"""Submit only a validated formula through an isolated Git index. Never stage user files."""
import datetime
import json
import os
from pathlib import Path
import subprocess
import tempfile
from formula import validate

ROOT = Path(__file__).resolve().parents[1]
REMOTE = 'https://github.com/rayhewei/stock-china-gpt.git'


def submit(day,expression,slot=None):
    from candles import split
    pattern,expr = split(expression)
    discovery = expression.startswith('discover:')
    ensemble = expression.startswith('blend:')
    if ensemble:
        from blend import decode
        decode(expression)
    elif discovery:
        from features import parse
        parse(expression)
    elif expr or not pattern:
        validate(expr)
    key = ('4' if ensemble else '3' if discovery else '2' if pattern else '1')+datetime.date.fromisoformat(day).strftime('%Y%m%d')
    if slot is not None:
        if slot not in (8,12,16,20):
            raise ValueError('unknown research slot')
        key += f'{slot:02d}'
    update_registry('V1/proposals.json',key,expression,'V1 prospective evaluation '+day)


def receipt(token,review):
    update_registry('V1/promotion_reviews.json',token,review,'V1 independent review '+review['asof'])


def update_registry(path,key,expression,message):
    with tempfile.TemporaryDirectory() as tmp:
        env = dict(os.environ,GIT_INDEX_FILE=str(Path(tmp)/'index'),GIT_TERMINAL_PROMPT='0')
        def git(*args,data=None):
            return subprocess.check_output(['git',*args],cwd=ROOT,env=env,input=data).decode().strip()
        git('fetch','--no-tags',REMOTE,'refs/heads/main')
        parent = git('rev-parse','FETCH_HEAD')
        proposals = json.loads(git('show',parent+':'+path))
        if expression in proposals.values():
            return
        if key in proposals and (path=='V1/proposals.json' or proposals[key]['asof']>=expression['asof']):
            raise ValueError('date already submitted')
        proposals[key] = expression
        blob = git('hash-object','-w','--stdin',data=(json.dumps(proposals,indent=2)+'\n').encode())
        git('read-tree',parent)
        git('update-index','--add','--cacheinfo','100644',blob,path)
        tree = git('write-tree')
        commit = git('commit-tree',tree,'-p',parent,'-m',message)
        git('push',REMOTE,commit+':refs/heads/main')
