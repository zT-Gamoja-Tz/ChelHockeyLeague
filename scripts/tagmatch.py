"""Gamertag matching: maps a typed gamertag to an existing league player when it is clearly the same person.
Same rules as matchTag_ in draft-entry-relay.gs. Rules, on tags lowercased with spaces/symbols removed:
  1. exact match, or an admin alias (data/admin.json "aliases": {"typed": "Existing"})
  2. same name with only digits added/dropped at the end, both at least 5 letters (nikkezz -> nikkezz69)
  3. one letter different/missing/extra, both at least 7 characters (thefeechantor -> thefeechanator)
  4. two letters different, both at least 10 characters
Only a single clear candidate is used; two or more candidates means no match. admin.json "not_same": [["a","b"]] blocks a pair.
"""
import re

def norm(s): return re.sub(r'[^a-z0-9]', '', str(s or '').lower())

def lev(a, b, cap=3):
    if abs(len(a) - len(b)) > cap: return cap + 1
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i] + [0] * len(b)
        for j, cb in enumerate(b, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb))
        prev = cur
    return prev[-1]

def close(a, b):
    if a == b: return True
    s, l = (a, b) if len(a) <= len(b) else (b, a)
    if len(s) >= 5 and l.startswith(s) and l[len(s):].isdigit(): return True
    d = lev(a, b)
    return (min(len(a), len(b)) >= 7 and d <= 1) or (min(len(a), len(b)) >= 10 and d <= 2)

def match(tag, names, aliases=None, not_same=()):
    """Return the existing name for tag, or None. names: iterable of existing player names."""
    aliases = {norm(k): v for k, v in (aliases or {}).items()}
    n = norm(tag)
    if not n: return None
    if n in aliases: return aliases[n]
    names = list(dict.fromkeys(names))
    exact = [m for m in names if norm(m) == n]
    if exact: return exact[0]
    blocked = {frozenset((norm(a), norm(b))) for a, b in not_same}
    cands = [m for m in names if frozenset((n, norm(m))) not in blocked and close(n, norm(m))]
    return cands[0] if len(cands) == 1 else None
