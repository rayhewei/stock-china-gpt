"""Causal time-series language. Interpret validated nodes only, never execute generated Python."""
import ast
from functools import lru_cache
import operator
import re
import numpy as np

PREFIX = 'discover:'
BINARY = {ast.Add:operator.add,ast.Sub:operator.sub,ast.Mult:operator.mul,ast.Div:operator.truediv}
FIELDS = {'open','high','low','close','volume'}
WINDOWS = {'lag','mean','std','highest','lowest','rank','corr'}


@lru_cache(maxsize=256)
def parse(source):
    prefix,name,expr = source.split(':',2)
    if prefix!='discover' or not re.fullmatch('[a-z][a-z0-9_]{2,60}',name):
        raise ValueError('category')
    if len(expr)>220 or not expr.isascii() or '#' in expr:
        raise ValueError('expression')
    tree = ast.parse(expr.removeprefix('breakout|'),mode='eval').body
    calls = [node for node in ast.walk(tree) if isinstance(node,ast.Call)]
    if not 1<=len(calls)<=12 or len(list(ast.walk(tree)))>100:
        raise ValueError('complexity')

    def check(node):
        if isinstance(node,ast.Name) and node.id in FIELDS:
            return True
        if isinstance(node,ast.Constant) and type(node.value) in (int,float) and 0<=node.value<=250:
            return False
        if isinstance(node,ast.UnaryOp) and isinstance(node.op,ast.USub):
            return check(node.operand)
        if isinstance(node,ast.BinOp) and type(node.op) in BINARY:
            if isinstance(node.op,ast.Div) and isinstance(node.right,ast.Constant) and node.right.value==0:
                raise ValueError('zero divisor')
            left,right = check(node.left),check(node.right)
            if not (left or right):
                raise ValueError('constant-only arithmetic')
            return True
        if isinstance(node,ast.Call) and isinstance(node.func,ast.Name) and not node.keywords:
            fn = node.func.id
            if fn=='abs' and len(node.args)==1 and check(node.args[0]):
                return True
            if fn in WINDOWS and len(node.args)==(3 if fn=='corr' else 2):
                n = node.args[-1]
                if (isinstance(n,ast.Constant) and type(n.value) is int
                        and (1 if fn=='lag' else 2)<=n.value<=120
                        and all(check(a) for a in node.args[:-1])):
                    return True
        raise ValueError('unsupported or noncausal expression')
    check(tree)
    if not any(c.func.id in WINDOWS for c in calls):
        raise ValueError('missing rolling operation')
    return tree


def fingerprint(source):
    return ast.dump(parse(source))


def score(source,df):
    def visit(t):
        if isinstance(t,ast.Name):
            return df[t.id].astype(float)
        if isinstance(t,ast.Constant):
            return float(t.value)
        if isinstance(t,ast.UnaryOp):
            return -visit(t.operand)
        if isinstance(t,ast.BinOp):
            a,b = visit(t.left),visit(t.right)
            if isinstance(t.op,ast.Div):
                if isinstance(b,float):
                    if not b:
                        return a*float('nan')
                else:
                    b = b.where(b!=0)
            return BINARY[type(t.op)](a,b)
        fn = t.func.id
        x = visit(t.args[0])
        if fn=='abs':
            return x.abs()
        n = t.args[-1].value
        if fn=='lag':
            return x.shift(n)
        roll = x.rolling(n,min_periods=n)
        if fn=='corr':
            return roll.corr(visit(t.args[1]))
        if fn=='rank':
            return roll.rank(pct=True)
        return {'std':roll.std,'mean':roll.mean,'highest':roll.max,'lowest':roll.min}[fn]()
    with np.errstate(all='ignore'):
        return visit(parse(source)).to_numpy(dtype=float)
