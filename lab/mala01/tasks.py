"""Deterministic task fixtures and host-side oracle cases. Never import candidate code."""
from dataclasses import dataclass
import random

@dataclass(frozen=True)
class Task:
    id: str
    family: str
    prompt: str
    files: dict[str, str]
    cases: list[tuple[list, object]]

FAMILIES = ('clamp', 'parser', 'aggregate', 'dependency')

def make_task(family: str, seed: int) -> Task:
    r = random.Random(seed)
    common = ' Repair the implementation in the workspace. Keep solution.solve callable with the specified signature. Do not add dependencies. Use the provided tools to inspect and test your work.'
    if family == 'clamp':
        lo = r.randint(-20, -1); hi = r.randint(1, 20)
        prompt = f'Fix solution.solve(value): for an integer return it clamped inclusively to [{lo}, {hi}]. Example: solve({hi+3}) == {hi}.'
        files = {'solution.py': f'def solve(value):\n    return min({lo}, max({hi}, value))\n'}
        vals = [lo-1, lo, lo+1, hi-1, hi, hi+1, 0] + [r.randint(lo-50, hi+50) for _ in range(17)]
        cases = [([v], max(lo,min(hi,v))) for v in vals]
    elif family == 'parser':
        sep = r.choice([':', '|', ';'])
        prompt = f'Fix solution.solve(text): split on {sep!r}, trim whitespace, ignore empty fields, return a list of the remaining strings in order. Example: solve({("a"+sep+" "+sep+" b ")!r}) == ["a", "b"].'
        files = {'solution.py': f'def solve(text):\n    return text.split({sep!r})\n'}
        vals = ['', sep, '   ', f'a{sep} {sep} b ', f'{sep}a{sep}a{sep}']
        vals += [sep.join(r.choices([' a ', 'x', '', '   ', 'q q', '\tB', '0'], k=r.randint(0,8))) for _ in range(19)]
        cases = [([v], [x.strip() for x in v.split(sep) if x.strip()]) for v in vals]
    elif family == 'aggregate':
        prompt = 'Fix solution.solve(rows): rows is a list of [name, integer] pairs. Return a dictionary summing all values for each name, including zero and negative totals. Example: solve([["a",2],["a",3]]) == {"a":5}.'
        files = {'solution.py': 'def solve(rows):\n    totals = {}\n    for name, value in rows:\n        totals[name] = value\n    return totals\n'}
        vals = [[], [['a',2],['a',3]], [['b',0]], [['a',-1],['a',1]], [['x',1],['y',-2]]]
        vals += [[[r.choice(['a','b','x','z']),r.randint(-9,9)] for _ in range(r.randint(0,12))] for _ in range(19)]
        cases = []
        for rows in vals:
            d = {}
            for k,v in rows: d[k] = d.get(k,0)+v
            cases.append(([rows],d))
    elif family == 'dependency':
        scale=r.randint(2,9); offset=r.randint(-8,8)
        prompt=f'Fix the two-file calculation: solution.solve(values) must return the sum of (v * {scale} + {offset}) for all integers in values. Empty list returns 0. Example: solve([1,2]) == {3*scale+2*offset}.'
        files={'solution.py':'from helper import transform\n\ndef solve(values):\n    return sum(transform(v) for v in values)\n', 'helper.py':f'def transform(v):\n    return v * {scale} - ({offset}) + 1\n'}
        vals=[[],[0],[1,2],[-2,0,3]]+[[r.randint(-12,12) for _ in range(r.randint(0,10))] for _ in range(20)]
        cases=[([v],sum(x*scale+offset for x in v)) for v in vals]
    else: raise ValueError(f'unknown family: {family}')
    return Task(f'{family}-{seed}',family,prompt+common,files,cases)
