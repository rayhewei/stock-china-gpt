"""Small vector arithmetic interpreter. No eval, imports, calls, or subscripts in strategies."""
import ast
from functools import lru_cache
import math
import operator

FEATURES = 'day absolute_return week month fast slow volume peak finish span body surge drop'.split()
OPS = {ast.Add:operator.add,ast.Sub:operator.sub,ast.Mult:operator.mul}


@lru_cache(maxsize=128)
def validate(source):
    if len(source)>400 or not source.isascii() or '#' in source:
        raise ValueError('formula length or charset')
    tree = ast.parse(source,mode='eval')
    names = set()
    nodes = list(ast.walk(tree))
    if len(nodes)>35:
        raise ValueError('formula too complex')
    for node in nodes:
        if type(node) not in (ast.Expression,ast.BinOp,ast.UnaryOp,ast.USub,ast.Load,ast.Name,ast.Constant,*OPS):
            raise ValueError('forbidden expression')
        if isinstance(node,ast.Name):
            names.add(node.id)
        if isinstance(node,ast.Constant) and (type(node.value) not in (int,float) or not -5<=node.value<=5):
            raise ValueError('invalid constant')
    if not names.issubset(FEATURES) or not 2<=len(names)<=8:
        raise ValueError('invalid features')
    return tree.body


def score(source,x):
    def visit(n):
        if isinstance(n,ast.Name):
            return x[:,FEATURES.index(n.id)]
        if isinstance(n,ast.Constant):
            return float(n.value)
        if isinstance(n,ast.UnaryOp):
            return -visit(n.operand)
        return OPS[type(n.op)](visit(n.left),visit(n.right))
    return visit(validate(source))
