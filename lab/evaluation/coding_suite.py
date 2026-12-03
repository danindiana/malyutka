"""Independent non-pilot multi-file coding benchmark suite (MALA-02 additive).

Provides 6 algorithmic/engineering Python task families completely disjoint from
the frozen MALA-01 v0.1.0 pilot (clamp/parser/aggregate/dependency), with
strictly disjoint train / dev / sealed_holdout splits and 30 hidden oracle
cases per task.

Reference solutions are retained in-memory ONLY for offline oracle self-tests
and M4/M5 training on the `train` split — NEVER written into agent workspaces.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import random
from typing import Any


FAMILIES: tuple[str, ...] = (
    "intervals",
    "rle_codec",
    "lru_cache",
    "expr_eval",
    "toposort",
    "hunk_patch",
)

TRAIN_SEEDS: tuple[int, ...] = (301, 302, 303)
DEV_SEEDS: tuple[int, ...] = (401, 402)
SEALED_HOLDOUT_SEEDS: tuple[int, ...] = (901, 902, 903)


@dataclass(frozen=True)
class CodingTask:
    task_id: str
    family: str
    seed: int
    split: str
    prompt: str
    buggy_files: dict[str, str]
    reference_files: dict[str, str]
    oracle_cases: list[dict[str, Any]]

    def public_manifest_entry(self) -> dict[str, Any]:
        """Hashable entry omitting reference solutions and hidden oracle cases."""
        return {
            "id": self.task_id,
            "family": self.family,
            "seed": self.seed,
            "split": self.split,
            "file_names": sorted(self.buggy_files.keys()),
            "prompt_sha256": hashlib.sha256(self.prompt.encode("utf-8")).hexdigest(),
            "oracle_case_count": len(self.oracle_cases),
        }


def _gen_intervals(seed: int, split: str) -> CodingTask:
    rng = random.Random(seed * 1009 + 1)
    touch = rng.choice([0, 1])  # 0 => overlap only (a <= cur_b); 1 => touching/adjacent (a <= cur_b + 1)
    gap_min = rng.randint(2, 4)

    def ref_solve(intervals: list[list[int]], min_gap: int = gap_min) -> dict[str, list[list[int]]]:
        valid = sorted((int(a), int(b)) for a, b in intervals if a <= b)
        if not valid:
            return {"merged": [], "gaps": []}
        merged: list[list[int]] = [[valid[0][0], valid[0][1]]]
        for a, b in valid[1:]:
            if a <= merged[-1][1] + touch:
                if b > merged[-1][1]:
                    merged[-1][1] = b
            else:
                merged.append([a, b])
        gaps: list[list[int]] = []
        for i in range(len(merged) - 1):
            g_start = merged[i][1] + 1
            g_end = merged[i + 1][0] - 1
            if g_end - g_start + 1 >= min_gap:
                gaps.append([g_start, g_end])
        return {"merged": merged, "gaps": gaps}

    merge_rule = "overlapping or adjacent (next_start <= cur_end + 1)" if touch == 1 else "overlapping (next_start <= cur_end)"
    prompt = (
        f"Fix solution.solve(intervals, min_gap={gap_min}): given a list of [start, end] integer intervals, "
        f"discard invalid intervals where start > end, sort and merge {merge_rule} intervals into sorted [start, end] pairs, "
        f"and compute all strictly internal integer gaps [prev_end + 1, next_start - 1] whose inclusive integer length "
        f"(end - start + 1) is >= min_gap. Return {{\"merged\": [...], \"gaps\": [...]}}. "
        "Inspect and test solution.py using the provided tools without adding dependencies."
    )
    buggy = (
        f"def solve(intervals, min_gap={gap_min}):\n"
        "    if not intervals:\n"
        "        return {'merged': [], 'gaps': []}\n"
        "    # BUG: forgets to discard start > end, fails to sort, wrong merge/gap condition\n"
        "    merged = [list(intervals[0])]\n"
        "    for a, b in intervals[1:]:\n"
        "        if a < merged[-1][1]:\n"
        "            merged[-1][1] = b\n"
        "        else:\n"
        "            merged.append([a, b])\n"
        "    return {'merged': merged, 'gaps': []}\n"
    )
    reference = (
        f"def solve(intervals, min_gap={gap_min}):\n"
        "    valid = sorted((int(a), int(b)) for a, b in intervals if a <= b)\n"
        "    if not valid:\n"
        "        return {'merged': [], 'gaps': []}\n"
        "    merged = [[valid[0][0], valid[0][1]]]\n"
        "    for a, b in valid[1:]:\n"
        f"        if a <= merged[-1][1] + {touch}:\n"
        "            if b > merged[-1][1]:\n"
        "                merged[-1][1] = b\n"
        "        else:\n"
        "            merged.append([a, b])\n"
        "    gaps = []\n"
        "    for i in range(len(merged) - 1):\n"
        "        gs = merged[i][1] + 1\n"
        "        ge = merged[i + 1][0] - 1\n"
        "        if ge - gs + 1 >= min_gap:\n"
        "            gaps.append([gs, ge])\n"
        "    return {'merged': merged, 'gaps': gaps}\n"
    )
    cases = [
        {"args": [[], gap_min], "expected": ref_solve([], gap_min)},
        {"args": [[[5, 2], [9, 8]], gap_min], "expected": ref_solve([[5, 2], [9, 8]], gap_min)},
        {"args": [[[1, 3], [4, 6], [10, 12]], gap_min], "expected": ref_solve([[1, 3], [4, 6], [10, 12]], gap_min)},
        {"args": [[[1, 10], [2, 5], [3, 7]], gap_min], "expected": ref_solve([[1, 10], [2, 5], [3, 7]], gap_min)},
    ]
    while len(cases) < 30:
        n = rng.randint(1, 8)
        ivs = [[rng.randint(-10, 20), rng.randint(-10, 20)] for _ in range(n)]
        mg = rng.choice([1, gap_min, gap_min + 2])
        cases.append({"args": [ivs, mg], "expected": ref_solve(ivs, mg)})
    return CodingTask(
        task_id=f"intervals-{seed}",
        family="intervals",
        seed=seed,
        split=split,
        prompt=prompt,
        buggy_files={"solution.py": buggy},
        reference_files={"solution.py": reference},
        oracle_cases=cases,
    )


def _gen_rle_codec(seed: int, split: str) -> CodingTask:
    rng = random.Random(seed * 1009 + 2)
    esc = rng.choice(["#", "~", "@"])
    min_run = rng.choice([3, 4])

    def ref_solve(mode: str, text: str) -> str | None:
        if mode == "encode":
            out: list[str] = []
            i = 0
            n = len(text)
            while i < n:
                ch = text[i]
                if ch == esc:
                    out.append(esc + esc)
                    i += 1
                    continue
                j = i + 1
                while j < n and text[j] == ch:
                    j += 1
                run_len = j - i
                if run_len >= min_run:
                    out.append(f"{esc}{run_len}:{ch}")
                else:
                    out.append(ch * run_len)
                i = j
            return "".join(out)
        if mode == "decode":
            out = []
            i = 0
            n = len(text)
            while i < n:
                if text[i] != esc:
                    out.append(text[i])
                    i += 1
                    continue
                if i + 1 >= n:
                    return None
                if text[i + 1] == esc:
                    out.append(esc)
                    i += 2
                    continue
                j = i + 1
                while j < n and text[j].isdigit():
                    j += 1
                if j == i + 1 or j + 1 >= n or text[j] != ":":
                    return None
                cnt = int(text[i + 1 : j])
                if cnt < min_run or text[j + 1] == esc:
                    return None
                out.append(text[j + 1] * cnt)
                i = j + 2
            return "".join(out)
        return None

    prompt = (
        f"Fix solution.solve(mode, text): implement reversible run-length coding with escape char {esc!r} and min_run={min_run}. "
        f"When mode == 'encode': every literal {esc!r} becomes {esc + esc!r} (never run-encoded); any other maximal run of length >= {min_run} "
        f"becomes '{esc}<count>:<char>'; shorter runs stay literal. "
        f"When mode == 'decode': invert the encoding and return None on any malformed escape, missing ':', count < {min_run}, "
        f"trailing lone {esc!r}, or encoded escape char. For any unknown mode return None. "
        "Inspect and test solution.py using the provided tools."
    )
    buggy = (
        f"ESC = {esc!r}\nMIN_RUN = {min_run}\n\n"
        "def solve(mode, text):\n"
        "    if mode == 'encode':\n"
        "        return text  # BUG: no encoding or escaping\n"
        "    if mode == 'decode':\n"
        "        return text  # BUG: no decoding or validation\n"
        "    return None\n"
    )
    reference = (
        f"ESC = {esc!r}\nMIN_RUN = {min_run}\n\n"
        "def solve(mode, text):\n"
        "    if mode == 'encode':\n"
        "        out = []\n"
        "        i = 0\n"
        "        n = len(text)\n"
        "        while i < n:\n"
        "            ch = text[i]\n"
        "            if ch == ESC:\n"
        "                out.append(ESC + ESC)\n"
        "                i += 1\n"
        "                continue\n"
        "            j = i + 1\n"
        "            while j < n and text[j] == ch:\n"
        "                j += 1\n"
        "            run_len = j - i\n"
        "            if run_len >= MIN_RUN:\n"
        "                out.append(f'{ESC}{run_len}:{ch}')\n"
        "            else:\n"
        "                out.append(ch * run_len)\n"
        "            i = j\n"
        "        return ''.join(out)\n"
        "    if mode == 'decode':\n"
        "        out = []\n"
        "        i = 0\n"
        "        n = len(text)\n"
        "        while i < n:\n"
        "            if text[i] != ESC:\n"
        "                out.append(text[i])\n"
        "                i += 1\n"
        "                continue\n"
        "            if i + 1 >= n:\n"
        "                return None\n"
        "            if text[i + 1] == ESC:\n"
        "                out.append(ESC)\n"
        "                i += 2\n"
        "                continue\n"
        "            j = i + 1\n"
        "            while j < n and text[j].isdigit():\n"
        "                j += 1\n"
        "            if j == i + 1 or j + 1 >= n or text[j] != ':':\n"
        "                return None\n"
        "            cnt = int(text[i + 1 : j])\n"
        "            if cnt < MIN_RUN or text[j + 1] == ESC:\n"
        "                return None\n"
        "            out.append(text[j + 1] * cnt)\n"
        "            i = j + 2\n"
        "        return ''.join(out)\n"
        "    return None\n"
    )
    samples = [
        "",
        "ab",
        "a" * min_run + "b" + esc + esc + "c" * (min_run + 2),
        esc * 5 + "1111" + ":::" + "z" * (min_run - 1),
    ]
    cases = []
    for s in samples:
        enc = ref_solve("encode", s)
        cases.append({"args": ["encode", s], "expected": enc})
        cases.append({"args": ["decode", enc], "expected": s})
    # Malformed decode cases
    malformed = [
        esc,
        f"{esc}1:a",
        f"{esc}{min_run - 1}:a",
        f"{esc}{min_run}:",
        f"{esc}{min_run}:{esc}",
        f"{esc}abc:x",
        f"ok{esc}5x",
    ]
    for bad in malformed:
        cases.append({"args": ["decode", bad], "expected": None})
    cases.append({"args": ["unknown", "abc"], "expected": None})
    alphabet = ["a", "b", "c", "1", ":", esc]
    while len(cases) < 30:
        parts = [rng.choice(alphabet) * rng.randint(1, 6) for _ in range(rng.randint(1, 6))]
        raw = "".join(parts)
        enc = ref_solve("encode", raw)
        cases.append({"args": ["encode", raw], "expected": enc})
        if len(cases) < 30:
            cases.append({"args": ["decode", enc], "expected": raw})
    return CodingTask(
        task_id=f"rle_codec-{seed}",
        family="rle_codec",
        seed=seed,
        split=split,
        prompt=prompt,
        buggy_files={"solution.py": buggy},
        reference_files={"solution.py": reference},
        oracle_cases=cases[:30],
    )


def _gen_lru_cache(seed: int, split: str) -> CodingTask:
    rng = random.Random(seed * 1009 + 3)
    cap = rng.randint(2, 4)
    ttl = rng.randint(3, 6)

    def ref_solve(ops: list[list[Any]]) -> list[Any]:
        from collections import OrderedDict
        cache: OrderedDict[str, tuple[Any, int]] = OrderedDict()

        def purge(now: int) -> None:
            dead = [k for k, (_, exp) in cache.items() if now > exp]
            for k in dead:
                del cache[k]

        out: list[Any] = []
        for op in ops:
            kind = op[0]
            if kind == "put":
                _, k, v, now = op
                purge(now)
                if k in cache:
                    del cache[k]
                elif len(cache) >= cap:
                    cache.popitem(last=False)
                cache[k] = (v, now + ttl)
                out.append(None)
            elif kind == "get":
                _, k, now = op
                purge(now)
                if k not in cache:
                    out.append(None)
                else:
                    v, exp = cache[k]
                    cache.move_to_end(k)
                    out.append(v)
            elif kind == "keys":
                _, now = op
                purge(now)
                out.append(list(cache.keys()))
        return out

    prompt = (
        f"Fix solution.solve(ops) and store.py: implement a bounded LRU cache with capacity={cap} and TTL={ttl}. "
        "Each op is ['put', key, value, now], ['get', key, now], or ['keys', now] with non-decreasing integer timestamps now. "
        f"An entry written at t expires strictly when now > t + {ttl} (so now == t + {ttl} is still live). "
        "Before every op, purge expired entries first (so expired entries never cause live LRU eviction). "
        "Updating an existing key overwrites value, resets its expiry to now + ttl, and marks it most-recently used. "
        "'get' returns value (or None if missing/expired) and marks a live key most-recently used without extending its expiry. "
        "'put' appends None to output; 'keys' appends current live keys from least-recently used to most-recently used. "
        "Inspect and fix both store.py and solution.py."
    )
    buggy_store = (
        f"CAP = {cap}\nTTL = {ttl}\n\n"
        "def is_expired(written_at, now):\n"
        "    # BUG: off-by-one (> vs >=)\n"
        "    return now >= written_at + TTL\n"
    )
    ref_store = (
        f"CAP = {cap}\nTTL = {ttl}\n\n"
        "def is_expired(written_at, now):\n"
        "    return now > written_at + TTL\n"
    )
    buggy_sol = (
        "from store import CAP, is_expired\n\n"
        "def solve(ops):\n"
        "    # BUG: ignores LRU order and does not purge expired items before eviction\n"
        "    data = {}\n"
        "    out = []\n"
        "    for op in ops:\n"
        "        if op[0] == 'put':\n"
        "            data[op[1]] = (op[2], op[3])\n"
        "            out.append(None)\n"
        "        elif op[0] == 'get':\n"
        "            item = data.get(op[1])\n"
        "            out.append(None if not item or is_expired(item[1], op[2]) else item[0])\n"
        "        elif op[0] == 'keys':\n"
        "            out.append(list(data.keys()))\n"
        "    return out\n"
    )
    ref_sol = (
        "from collections import OrderedDict\n"
        "from store import CAP, is_expired\n\n"
        "def solve(ops):\n"
        "    cache = OrderedDict()\n"
        "    def purge(now):\n"
        "        dead = [k for k, (_, wt) in cache.items() if is_expired(wt, now)]\n"
        "        for k in dead:\n"
        "            del cache[k]\n"
        "    out = []\n"
        "    for op in ops:\n"
        "        kind = op[0]\n"
        "        if kind == 'put':\n"
        "            _, k, v, now = op\n"
        "            purge(now)\n"
        "            if k in cache:\n"
        "                del cache[k]\n"
        "            elif len(cache) >= CAP:\n"
        "                cache.popitem(last=False)\n"
        "            cache[k] = (v, now)\n"
        "            out.append(None)\n"
        "        elif kind == 'get':\n"
        "            _, k, now = op\n"
        "            purge(now)\n"
        "            if k not in cache:\n"
        "                out.append(None)\n"
        "            else:\n"
        "                v, _ = cache[k]\n"
        "                cache.move_to_end(k)\n"
        "                out.append(v)\n"
        "        elif kind == 'keys':\n"
        "            _, now = op\n"
        "            purge(now)\n"
        "            out.append(list(cache.keys()))\n"
        "    return out\n"
    )
    cases = [
        {
            "args": [[["put", "a", 1, 0], ["get", "a", ttl], ["get", "a", ttl + 1], ["keys", ttl + 1]]],
            "expected": ref_solve([["put", "a", 1, 0], ["get", "a", ttl], ["get", "a", ttl + 1], ["keys", ttl + 1]]),
        },
        {
            "args": [[["put", "a", 1, 0], ["put", "b", 2, 0], ["get", "a", 1], ["put", "c", 3, 1], ["put", "d", 4, 1], ["put", "e", 5, 1], ["keys", 1]]],
            "expected": ref_solve([["put", "a", 1, 0], ["put", "b", 2, 0], ["get", "a", 1], ["put", "c", 3, 1], ["put", "d", 4, 1], ["put", "e", 5, 1], ["keys", 1]]),
        },
    ]
    keys = ["a", "b", "c", "d", "e", "f"]
    while len(cases) < 30:
        t = 0
        ops: list[list[Any]] = []
        for _ in range(rng.randint(6, 16)):
            t += rng.choice([0, 0, 1, 2, ttl])
            kind = rng.choice(["put", "put", "get", "keys"])
            if kind == "put":
                ops.append(["put", rng.choice(keys), rng.randint(1, 99), t])
            elif kind == "get":
                ops.append(["get", rng.choice(keys), t])
            else:
                ops.append(["keys", t])
        cases.append({"args": [ops], "expected": ref_solve(ops)})
    return CodingTask(
        task_id=f"lru_cache-{seed}",
        family="lru_cache",
        seed=seed,
        split=split,
        prompt=prompt,
        buggy_files={"store.py": buggy_store, "solution.py": buggy_sol},
        reference_files={"store.py": ref_store, "solution.py": ref_sol},
        oracle_cases=cases,
    )


def _gen_expr_eval(seed: int, split: str) -> CodingTask:
    rng = random.Random(seed * 1009 + 4)
    allow_mod = (seed % 2 == 1)

    def ref_solve(expr: str) -> int | None:
        if not isinstance(expr, str):
            return None
        tokens: list[str] = []
        i = 0
        n = len(expr)
        while i < n:
            ch = expr[i]
            if ch.isspace():
                i += 1
            elif ch.isdigit():
                j = i + 1
                while j < n and expr[j].isdigit():
                    j += 1
                tokens.append(expr[i:j])
                i = j
            elif expr[i : i + 2] == "//":
                tokens.append("//")
                i += 2
            elif ch in "+-*()" or (allow_mod and ch == "%"):
                tokens.append(ch)
                i += 1
            else:
                return None
        if not tokens:
            return None
        pos = [0]

        def parse_expr() -> int:
            val = parse_term()
            while pos[0] < len(tokens) and tokens[pos[0]] in ("+", "-"):
                op = tokens[pos[0]]
                pos[0] += 1
                rhs = parse_term()
                val = val + rhs if op == "+" else val - rhs
            return val

        def parse_term() -> int:
            val = parse_unary()
            ops = ("*", "//", "%") if allow_mod else ("*", "//")
            while pos[0] < len(tokens) and tokens[pos[0]] in ops:
                op = tokens[pos[0]]
                pos[0] += 1
                rhs = parse_unary()
                if op == "*":
                    val *= rhs
                elif op == "//":
                    if rhs == 0:
                        raise ZeroDivisionError()
                    val //= rhs
                else:
                    if rhs == 0:
                        raise ZeroDivisionError()
                    val %= rhs
            return val

        def parse_unary() -> int:
            if pos[0] < len(tokens) and tokens[pos[0]] in ("+", "-"):
                op = tokens[pos[0]]
                pos[0] += 1
                v = parse_unary()
                return v if op == "+" else -v
            return parse_primary()

        def parse_primary() -> int:
            if pos[0] >= len(tokens):
                raise ValueError("eof")
            tok = tokens[pos[0]]
            if tok == "(":
                pos[0] += 1
                v = parse_expr()
                if pos[0] >= len(tokens) or tokens[pos[0]] != ")":
                    raise ValueError("missing )")
                pos[0] += 1
                return v
            if tok.isdigit():
                pos[0] += 1
                return int(tok)
            raise ValueError("unexpected")

        try:
            ans = parse_expr()
            if pos[0] != len(tokens):
                return None
            return ans
        except (ValueError, ZeroDivisionError):
            return None

    ops_desc = "+, -, *, // (Python floor division), % (modulo)" if allow_mod else "+, -, *, // (Python floor division)"
    prompt = (
        f"Fix solution.solve(expr): parse and evaluate integer arithmetic expressions supporting {ops_desc}, "
        "parentheses, whitespace, and unary +/- with standard precedence (unary > * // > + -; left-associative). "
        "Do NOT call eval/exec. Return the integer result, or None on empty input, invalid characters/tokens, "
        "unmatched parentheses, syntax errors, or division/modulo by zero. Inspect and test solution.py."
    )
    buggy = (
        "def solve(expr):\n"
        "    # BUG: splits by spaces and ignores precedence, parens, unary ops, and errors\n"
        "    if not expr or not expr.strip():\n"
        "        return 0\n"
        "    return int(expr.strip()) if expr.strip().isdigit() else None\n"
    )
    reference = (
        f"ALLOW_MOD = {allow_mod!r}\n\n"
        "def solve(expr):\n"
        "    if not isinstance(expr, str):\n"
        "        return None\n"
        "    tokens = []\n"
        "    i = 0\n"
        "    n = len(expr)\n"
        "    while i < n:\n"
        "        ch = expr[i]\n"
        "        if ch.isspace():\n"
        "            i += 1\n"
        "        elif ch.isdigit():\n"
        "            j = i + 1\n"
        "            while j < n and expr[j].isdigit():\n"
        "                j += 1\n"
        "            tokens.append(expr[i:j])\n"
        "            i = j\n"
        "        elif expr[i:i+2] == '//':\n"
        "            tokens.append('//')\n"
        "            i += 2\n"
        "        elif ch in '+-*()' or (ALLOW_MOD and ch == '%'):\n"
        "            tokens.append(ch)\n"
        "            i += 1\n"
        "        else:\n"
        "            return None\n"
        "    if not tokens:\n"
        "        return None\n"
        "    pos = [0]\n"
        "    def parse_expr():\n"
        "        v = parse_term()\n"
        "        while pos[0] < len(tokens) and tokens[pos[0]] in ('+', '-'):\n"
        "            op = tokens[pos[0]]; pos[0] += 1\n"
        "            r = parse_term()\n"
        "            v = v + r if op == '+' else v - r\n"
        "        return v\n"
        "    def parse_term():\n"
        "        v = parse_unary()\n"
        "        ops = ('*', '//', '%') if ALLOW_MOD else ('*', '//')\n"
        "        while pos[0] < len(tokens) and tokens[pos[0]] in ops:\n"
        "            op = tokens[pos[0]]; pos[0] += 1\n"
        "            r = parse_unary()\n"
        "            if op == '*': v *= r\n"
        "            elif op == '//':\n"
        "                if r == 0: raise ZeroDivisionError()\n"
        "                v //= r\n"
        "            else:\n"
        "                if r == 0: raise ZeroDivisionError()\n"
        "                v %= r\n"
        "        return v\n"
        "    def parse_unary():\n"
        "        if pos[0] < len(tokens) and tokens[pos[0]] in ('+', '-'):\n"
        "            op = tokens[pos[0]]; pos[0] += 1\n"
        "            v = parse_unary()\n"
        "            return v if op == '+' else -v\n"
        "        return parse_primary()\n"
        "    def parse_primary():\n"
        "        if pos[0] >= len(tokens): raise ValueError()\n"
        "        tok = tokens[pos[0]]\n"
        "        if tok == '(':\n"
        "            pos[0] += 1\n"
        "            v = parse_expr()\n"
        "            if pos[0] >= len(tokens) or tokens[pos[0]] != ')': raise ValueError()\n"
        "            pos[0] += 1\n"
        "            return v\n"
        "        if tok.isdigit():\n"
        "            pos[0] += 1\n"
        "            return int(tok)\n"
        "        raise ValueError()\n"
        "    try:\n"
        "        ans = parse_expr()\n"
        "        return ans if pos[0] == len(tokens) else None\n"
        "    except (ValueError, ZeroDivisionError):\n"
        "        return None\n"
    )
    fixed = [
        "", "   ", "1 + 2 * 3", "(1 + 2) * 3", "-5 + --3", "-(2 + 3) * -4",
        "-7 // 2", "10 // 0", "(1 + 2", "1 + 2)", "1 / 2", "1 + * 2", "2 + (3 * (4 - 1))",
        "17 % 5" if allow_mod else "17 % 5",
    ]
    cases = [{"args": [e], "expected": ref_solve(e)} for e in fixed]
    bops = ["+", "-", "*", "//"] + (["%"] if allow_mod else [])
    while len(cases) < 30:
        a, b, c = rng.randint(1, 20), rng.randint(1, 15), rng.randint(1, 10)
        op1, op2 = rng.choice(bops), rng.choice(bops)
        sign = rng.choice(["", "-", "--"])
        expr = rng.choice([
            f"{sign}{a} {op1} {b} {op2} {c}",
            f"({sign}{a} {op1} {b}) {op2} {c}",
            f"{a} {op1} ({sign}{b} {op2} {c})",
        ])
        cases.append({"args": [expr], "expected": ref_solve(expr)})
    return CodingTask(
        task_id=f"expr_eval-{seed}",
        family="expr_eval",
        seed=seed,
        split=split,
        prompt=prompt,
        buggy_files={"solution.py": buggy},
        reference_files={"solution.py": reference},
        oracle_cases=cases[:30],
    )


def _gen_toposort(seed: int, split: str) -> CodingTask:
    rng = random.Random(seed * 1009 + 5)
    reverse_lex = (seed % 2 == 0)

    def ref_solve(nodes: list[str], edges: list[list[str]]) -> list[str] | None:
        import heapq
        node_set = set(nodes)
        if len(node_set) != len(nodes):
            return None
        adj: dict[str, set[str]] = {u: set() for u in nodes}
        indeg: dict[str, int] = {u: 0 for u in nodes}
        for u, v in edges:
            if u not in node_set or v not in node_set:
                return None
            if v not in adj[u]:
                adj[u].add(v)
                indeg[v] += 1
        if not reverse_lex:
            heap = [u for u in nodes if indeg[u] == 0]
            heapq.heapify(heap)
            order: list[str] = []
            while heap:
                u = heapq.heappop(heap)
                order.append(u)
                for v in adj[u]:
                    indeg[v] -= 1
                    if indeg[v] == 0:
                        heapq.heappush(heap, v)
        else:
            # Lexicographically largest: pick max available string at each step
            avail = {u for u in nodes if indeg[u] == 0}
            order = []
            while avail:
                u = max(avail)
                avail.remove(u)
                order.append(u)
                for v in adj[u]:
                    indeg[v] -= 1
                    if indeg[v] == 0:
                        avail.add(v)
        return order if len(order) == len(nodes) else None

    order_desc = "lexicographically largest" if reverse_lex else "lexicographically smallest"
    prompt = (
        f"Fix graph.py and solution.solve(nodes, edges): return the {order_desc} valid topological ordering "
        "of string nodes respecting directed edges [u, v] (u must precede v). Deduplicate repeated edges. "
        "Return None if nodes contains duplicates, if any edge references an unknown node, or if a cycle exists. "
        "Inspect and fix both graph.py and solution.py."
    )
    buggy_graph = (
        "def build_graph(nodes, edges):\n"
        "    # BUG: fails to deduplicate edges or reject unknown/duplicate nodes\n"
        "    adj = {u: [] for u in nodes}\n"
        "    indeg = {u: 0 for u in nodes}\n"
        "    for u, v in edges:\n"
        "        adj[u].append(v)\n"
        "        indeg[v] += 1\n"
        "    return adj, indeg\n"
    )
    ref_graph = (
        "def build_graph(nodes, edges):\n"
        "    node_set = set(nodes)\n"
        "    if len(node_set) != len(nodes):\n"
        "        return None\n"
        "    adj = {u: set() for u in nodes}\n"
        "    indeg = {u: 0 for u in nodes}\n"
        "    for u, v in edges:\n"
        "        if u not in node_set or v not in node_set:\n"
        "            return None\n"
        "        if v not in adj[u]:\n"
        "            adj[u].add(v)\n"
        "            indeg[v] += 1\n"
        "    return adj, indeg\n"
    )
    buggy_sol = (
        "from graph import build_graph\n\n"
        "def solve(nodes, edges):\n"
        "    # BUG: uses plain list pop(0) instead of deterministic lex tie-breaking\n"
        "    adj, indeg = build_graph(nodes, edges)\n"
        "    q = [u for u in nodes if indeg[u] == 0]\n"
        "    out = []\n"
        "    while q:\n"
        "        u = q.pop(0)\n"
        "        out.append(u)\n"
        "        for v in adj[u]:\n"
        "            indeg[v] -= 1\n"
        "            if indeg[v] == 0:\n"
        "                q.append(v)\n"
        "    return out\n"
    )
    ref_sol = (
        "from graph import build_graph\n\n"
        f"REVERSE_LEX = {reverse_lex!r}\n\n"
        "def solve(nodes, edges):\n"
        "    built = build_graph(nodes, edges)\n"
        "    if built is None:\n"
        "        return None\n"
        "    adj, indeg = built\n"
        "    avail = {u for u in nodes if indeg[u] == 0}\n"
        "    order = []\n"
        "    while avail:\n"
        "        u = max(avail) if REVERSE_LEX else min(avail)\n"
        "        avail.remove(u)\n"
        "        order.append(u)\n"
        "        for v in adj[u]:\n"
        "            indeg[v] -= 1\n"
        "            if indeg[v] == 0:\n"
        "                avail.add(v)\n"
        "    return order if len(order) == len(nodes) else None\n"
    )
    cases = [
        {"args": [[], []], "expected": []},
        {"args": [["a", "a"], []], "expected": None},
        {"args": [["a", "b"], [["a", "z"]]], "expected": None},
        {"args": [["a", "b"], [["a", "b"], ["b", "a"]]], "expected": None},
        {"args": [["c", "a", "b"], [["c", "b"], ["c", "b"]]], "expected": ref_solve(["c", "a", "b"], [["c", "b"], ["c", "b"]])},
    ]
    pool = [f"n{i}" for i in range(8)]
    while len(cases) < 30:
        k = rng.randint(3, 7)
        ns = rng.sample(pool, k)
        perm = list(ns)
        rng.shuffle(perm)
        edges = []
        if rng.random() < 0.2:
            # Inject cycle
            edges = [[perm[0], perm[1]], [perm[1], perm[2]], [perm[2], perm[0]]]
        else:
            for i in range(k):
                for j in range(i + 1, k):
                    if rng.random() < 0.35:
                        edges.append([perm[i], perm[j]])
                        if rng.random() < 0.2:
                            edges.append([perm[i], perm[j]])  # duplicate edge
        cases.append({"args": [ns, edges], "expected": ref_solve(ns, edges)})
    return CodingTask(
        task_id=f"toposort-{seed}",
        family="toposort",
        seed=seed,
        split=split,
        prompt=prompt,
        buggy_files={"graph.py": buggy_graph, "solution.py": buggy_sol},
        reference_files={"graph.py": ref_graph, "solution.py": ref_sol},
        oracle_cases=cases[:30],
    )


def _gen_hunk_patch(seed: int, split: str) -> CodingTask:
    rng = random.Random(seed * 1009 + 6)
    base_idx = rng.choice([0, 1])  # 0-based or 1-based start line

    def ref_solve(lines: list[str], hunks: list[list[Any]]) -> list[str] | None:
        parsed = []
        n = len(lines)
        for h in hunks:
            if len(h) != 3:
                return None
            start, old_lines, new_lines = h
            if not isinstance(start, int):
                return None
            s0 = start - base_idx
            e0 = s0 + len(old_lines)
            if s0 < 0 or e0 > n:
                return None
            if list(lines[s0:e0]) != list(old_lines):
                return None
            parsed.append((s0, e0, list(new_lines)))
        parsed.sort(key=lambda x: (x[0], x[1]))
        for i in range(len(parsed) - 1):
            s1, e1, _ = parsed[i]
            s2, e2, _ = parsed[i + 1]
            # Overlap check: empty insertion at same point or overlapping non-empty ranges
            if s2 < e1 or (s1 == e1 and s2 == s1):
                return None
        out: list[str] = []
        cur = 0
        for s0, e0, new_lines in parsed:
            out.extend(lines[cur:s0])
            out.extend(new_lines)
            cur = e0
        out.extend(lines[cur:])
        return out

    idx_name = "1-based" if base_idx == 1 else "0-based"
    prompt = (
        f"Fix solution.solve(lines, hunks): atomically apply line-replacement hunks to a list of string lines. "
        f"Each hunk is [start, expected_old_lines, new_lines] where start is a {idx_name} index into the ORIGINAL lines list. "
        "Validate ALL hunks before applying: start must be in-bounds (0 <= s0 <= s0 + len(old) <= len(lines)), "
        "lines[s0:s0+len(old)] must exactly equal expected_old_lines, and hunks must not overlap (nor have two empty insertions at the same start). "
        "Hunks may be passed in any order. Return None if any check fails; otherwise return the new patched list without mutating the input list."
    )
    buggy = (
        "def solve(lines, hunks):\n"
        "    # BUG: mutates in place, shifts indices across hunks, no overlap/context checks\n"
        "    out = list(lines)\n"
        "    for start, old, new in hunks:\n"
        "        out[start:start+len(old)] = new\n"
        "    return out\n"
    )
    reference = (
        f"BASE = {base_idx}\n\n"
        "def solve(lines, hunks):\n"
        "    parsed = []\n"
        "    n = len(lines)\n"
        "    for h in hunks:\n"
        "        if len(h) != 3:\n"
        "            return None\n"
        "        start, old_lines, new_lines = h\n"
        "        if not isinstance(start, int):\n"
        "            return None\n"
        "        s0 = start - BASE\n"
        "        e0 = s0 + len(old_lines)\n"
        "        if s0 < 0 or e0 > n:\n"
        "            return None\n"
        "        if list(lines[s0:e0]) != list(old_lines):\n"
        "            return None\n"
        "        parsed.append((s0, e0, list(new_lines)))\n"
        "    parsed.sort(key=lambda x: (x[0], x[1]))\n"
        "    for i in range(len(parsed) - 1):\n"
        "        s1, e1, _ = parsed[i]\n"
        "        s2, e2, _ = parsed[i + 1]\n"
        "        if s2 < e1 or (s1 == e1 and s2 == s1):\n"
        "            return None\n"
        "    out = []\n"
        "    cur = 0\n"
        "    for s0, e0, new_lines in parsed:\n"
        "        out.extend(lines[cur:s0])\n"
        "        out.extend(new_lines)\n"
        "        cur = e0\n"
        "    out.extend(lines[cur:])\n"
        "    return out\n"
    )
    base_lines = ["L0", "L1", "L2", "L3", "L4", "L5"]
    cases = [
        {"args": [base_lines, []], "expected": list(base_lines)},
        {"args": [base_lines, [[base_idx + 4, ["L4"], ["X", "Y"]], [base_idx + 1, ["L1", "L2"], ["Z"]]]], "expected": ref_solve(base_lines, [[base_idx + 4, ["L4"], ["X", "Y"]], [base_idx + 1, ["L1", "L2"], ["Z"]]])},
        {"args": [base_lines, [[base_idx + 1, ["L1", "L2"], ["A"]], [base_idx + 2, ["L2"], ["B"]]]], "expected": None},
        {"args": [base_lines, [[base_idx + 1, ["WRONG"], ["A"]]]], "expected": None},
        {"args": [base_lines, [[base_idx - 1, ["L0"], ["A"]]]], "expected": None},
        {"args": [base_lines, [[base_idx + 6, [], ["TAIL"]]]], "expected": ref_solve(base_lines, [[base_idx + 6, [], ["TAIL"]]])},
        {"args": [base_lines, [[base_idx + 2, [], ["A"]], [base_idx + 2, [], ["B"]]]], "expected": None},
    ]
    while len(cases) < 30:
        n = rng.randint(4, 10)
        ls = [f"line_{i}_{rng.randint(0, 9)}" for i in range(n)]
        hunks = []
        pos = 0
        while pos < n and len(hunks) < 3:
            step = rng.randint(0, 2)
            pos += step
            if pos > n:
                break
            span = rng.randint(0, min(2, n - pos))
            old = ls[pos : pos + span]
            new = [f"new_{rng.randint(0, 9)}" for _ in range(rng.randint(0, 3))]
            hunks.append([pos + base_idx, old, new])
            pos += max(1, span)
        rng.shuffle(hunks)
        if rng.random() < 0.2 and hunks:
            # Corrupt context on one hunk
            hunks[0] = [hunks[0][0], ["BAD_CTX"], hunks[0][2]]
        cases.append({"args": [ls, hunks], "expected": ref_solve(ls, hunks)})
    return CodingTask(
        task_id=f"hunk_patch-{seed}",
        family="hunk_patch",
        seed=seed,
        split=split,
        prompt=prompt,
        buggy_files={"solution.py": buggy},
        reference_files={"solution.py": reference},
        oracle_cases=cases[:30],
    )


_GENERATORS = {
    "intervals": _gen_intervals,
    "rle_codec": _gen_rle_codec,
    "lru_cache": _gen_lru_cache,
    "expr_eval": _gen_expr_eval,
    "toposort": _gen_toposort,
    "hunk_patch": _gen_hunk_patch,
}


def build_task(family: str, seed: int, split: str) -> CodingTask:
    if family not in _GENERATORS:
        raise ValueError(f"unknown coding suite family: {family!r}")
    return _GENERATORS[family](seed, split)


def build_split(split: str) -> list[CodingTask]:
    if split == "train":
        seeds = TRAIN_SEEDS
    elif split == "dev":
        seeds = DEV_SEEDS
    elif split == "sealed_holdout":
        seeds = SEALED_HOLDOUT_SEEDS
    else:
        raise ValueError(f"unknown split: {split!r}")
    return [build_task(fam, s, split) for fam in FAMILIES for s in seeds]


def write_oracle_script_payload(task: CodingTask) -> str:
    """JSON payload consumed by the read-only bubblewrap verifier."""
    return json.dumps({"task_id": task.task_id, "cases": task.oracle_cases}, sort_keys=True)
