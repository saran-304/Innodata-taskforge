"""Lexical and structural similarity measures (pure Python, deterministic)."""

from __future__ import annotations

import math
import re
from collections import Counter

STOP = set(
    """a an the and or of to in on for with without by is are be been it its this that
    these those as at from into when then than not no must should can may will each
    every any all only same new existing click command commands option options user
    users add adds added support supports value values function functions test tests
    use uses used using via per one two three also so if else do does""".split()
)


def tokens(text: str) -> list[str]:
    words = re.findall(r"[a-z][a-z0-9_]+", text.lower())
    out = []
    for w in words:
        if w in STOP or len(w) < 3:
            continue
        for part in w.split("_"):
            if len(part) >= 3 and part not in STOP:
                out.append(part[:-1] if part.endswith("s") and len(part) > 4 else part)
    return out


def jaccard(a: set, b: set) -> float:
    if not a and not b:
        return 0.0
    return len(a & b) / len(a | b)


def tfidf_cosine_matrix(docs: list[str]) -> list[list[float]]:
    toks = [Counter(tokens(d)) for d in docs]
    n = len(docs)
    df = Counter(t for c in toks for t in c)
    idf = {t: math.log((1 + n) / (1 + df[t])) + 1 for t in df}
    vecs = []
    for c in toks:
        v = {t: tf * idf[t] for t, tf in c.items()}
        norm = math.sqrt(sum(x * x for x in v.values())) or 1.0
        vecs.append({t: x / norm for t, x in v.items()})
    return [
        [sum(x * vj.get(t, 0.0) for t, x in vi.items()) for vj in vecs] for vi in vecs
    ]
