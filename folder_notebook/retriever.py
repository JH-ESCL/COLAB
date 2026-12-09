"""하이브리드 검색: 한국어 2-gram BM25(키워드) + 임베딩 벡터 유사도, RRF로 결합."""
from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass

import numpy as np

_WORD = re.compile(r"[0-9A-Za-z]+(?:[.,][0-9]+)*|[가-힣]+|[一-鿿぀-ヿ]+")


def tokenize(text: str) -> list[str]:
    toks = []
    for w in _WORD.findall(text.lower()):
        if w[0].isascii():
            toks.append(w)
        elif len(w) == 1:
            toks.append(w)
        else:
            toks.extend(w[i:i + 2] for i in range(len(w) - 1))
    return toks


@dataclass
class Hit:
    id: int
    rel: str
    name: str
    loc: str
    text: str
    src: str
    status: str
    score: float


class Retriever:
    def __init__(self, rows):
        self.rows = [dict(r) for r in rows]
        self.n = len(self.rows)
        self.postings: dict[str, list[tuple[int, int]]] = defaultdict(list)
        self.doclen = []
        for i, r in enumerate(self.rows):
            toks = tokenize(f"{r['name']} {r['loc']} {r['text']}")
            self.doclen.append(len(toks))
            for t, c in Counter(toks).items():
                self.postings[t].append((i, c))
        self.avgdl = (sum(self.doclen) / self.n) if self.n else 1.0
        embs = [r.get("emb") for r in self.rows]
        self.has_vectors = self.n > 0 and all(e is not None for e in embs)
        if self.has_vectors:
            m = np.vstack([np.frombuffer(e, dtype=np.float32) for e in embs])
            m /= np.linalg.norm(m, axis=1, keepdims=True) + 1e-9
            self.matrix = m
        else:
            self.matrix = None

    def bm25(self, query: str, k1: float = 1.4, b: float = 0.75) -> dict[int, float]:
        scores: dict[int, float] = defaultdict(float)
        for t in set(tokenize(query)):
            plist = self.postings.get(t)
            if not plist:
                continue
            idf = math.log(1 + (self.n - len(plist) + 0.5) / (len(plist) + 0.5))
            for i, tf in plist:
                dl = self.doclen[i]
                scores[i] += idf * tf * (k1 + 1) / (tf + k1 * (1 - b + b * dl / self.avgdl))
        return scores

    def search(self, query: str, k: int = 8, query_vec=None, allowed: set[str] | None = None,
               per_file_cap: int | None = 4) -> list[Hit]:
        if not self.n:
            return []
        ok = (lambda i: self.rows[i]["rel"] in allowed) if allowed is not None else (lambda i: True)
        pool = max(50, k * 2)
        kw = sorted(((s, i) for i, s in self.bm25(query).items() if ok(i)), reverse=True)[:pool]
        ranks = defaultdict(float)
        for r, (_, i) in enumerate(kw):
            ranks[i] += 1 / (60 + r)
        if query_vec is not None and self.matrix is not None and len(query_vec) == self.matrix.shape[1]:
            q = np.asarray(query_vec, dtype=np.float32)
            q /= np.linalg.norm(q) + 1e-9
            sims = self.matrix @ q
            order = [i for i in np.argsort(-sims)[:pool * 4] if ok(int(i))][:pool]
            for r, i in enumerate(order):
                ranks[int(i)] += 1 / (60 + r)
        best = sorted(ranks.items(), key=lambda x: -x[1])
        hits, per_file = [], defaultdict(int)
        for i, sc in best:
            row = self.rows[i]
            if per_file_cap and per_file[row["rel"]] >= per_file_cap:  # 한 파일이 결과를 독차지하지 않게
                continue
            per_file[row["rel"]] += 1
            hits.append(Hit(row["id"], row["rel"], row["name"], row["loc"], row["text"], row["src"], row["status"], sc))
            if len(hits) >= k:
                break
        return hits
