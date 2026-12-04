"""Deterministic offline backend implementing the same interface as SIE.

This is NOT a mock of the SIE wire protocol and it is never presented as the
real engine. It exists so RunbookPilot's agent, demo and tests run end-to-end
with no API key and no network - the exact situation of a fresh clone before
an SIE key is configured. Set ``SIE_API_KEY`` (Serverless) or ``SIE_BASE_URL``
(self-hosted sie-server) and the genuine SIE models take over through
``HttpSIEClient`` with zero agent-code changes.

How each capability is approximated locally:

* ``encode``   - hashed TF-IDF vectors (unigrams + bigrams, batch IDF),
                 L2-normalised, so cosine similarity behaves like a real
                 embedding retrieval stage on this corpus.
* ``score``    - cross-encoder stand-in: query-term coverage of each document
                 plus a bonus for exact phrase (bigram) hits.
* ``extract``  - pattern-based entity spotting for the SRE domain: k8s failure
                 modes, exit codes, HTTP status codes, FATAL lines, x509
                 errors, ``service=`` fields and pod names.
* ``classify`` - weighted keyword buckets per label, normalised to scores.
"""

from __future__ import annotations

import math
import re
import zlib

_DIM = 4096

_TOKEN_RE = re.compile(r"[a-z0-9]+")
_STOPWORDS = {
    "the", "a", "an", "and", "or", "of", "to", "in", "on", "for", "with",
    "is", "are", "was", "were", "be", "been", "it", "its", "this", "that",
    "at", "by", "from", "as", "if", "then", "than", "so", "such",
}


def tokenize(text: str) -> list[str]:
    return [t for t in _TOKEN_RE.findall(text.lower()) if t not in _STOPWORDS and len(t) > 1]


def _features(tokens: list[str]) -> list[str]:
    feats = list(tokens)
    feats.extend(f"{a}_{b}" for a, b in zip(tokens, tokens[1:]))
    return feats


def _bucket(feature: str) -> int:
    return zlib.crc32(feature.encode("utf-8")) % _DIM


class LocalSIEBackend:
    name = "local-fallback"

    # -- encode ------------------------------------------------------------
    def encode(self, texts: list[str]) -> list[list[float]]:
        docs = [_features(tokenize(t)) for t in texts]
        n = len(docs)
        df: dict[str, int] = {}
        for feats in docs:
            for f in set(feats):
                df[f] = df.get(f, 0) + 1
        vectors: list[list[float]] = []
        for feats in docs:
            vec = [0.0] * _DIM
            counts: dict[str, int] = {}
            for f in feats:
                counts[f] = counts.get(f, 0) + 1
            for f, c in counts.items():
                idf = math.log((n + 1) / (df.get(f, 1) + 0.5)) + 1.0
                vec[_bucket(f)] += (1.0 + math.log(c)) * idf
            norm = math.sqrt(sum(v * v for v in vec)) or 1.0
            vectors.append([v / norm for v in vec])
        return vectors

    # -- score (rerank) ------------------------------------------------------
    def score(self, query: str, texts: list[str]) -> list[float]:
        q_tokens = tokenize(query)
        q_set = set(q_tokens)
        q_bigrams = set(zip(q_tokens, q_tokens[1:]))
        scores: list[float] = []
        for text in texts:
            t_tokens = tokenize(text)
            t_set = set(t_tokens)
            if not q_set:
                scores.append(0.0)
                continue
            coverage = len(q_set & t_set) / len(q_set)
            t_bigrams = set(zip(t_tokens, t_tokens[1:]))
            phrase = len(q_bigrams & t_bigrams) / max(1, len(q_bigrams))
            scores.append(round(0.75 * coverage + 0.25 * phrase, 6))
        return scores

    # -- extract -------------------------------------------------------------
    _ERROR_PATTERNS = [
        (r"\b(OOMKilled|CrashLoopBackOff|DiskPressure|ImagePullBackOff|ErrImagePull|"
         r"ECONNREFUSED|ECONNRESET|ETIMEDOUT|NXDOMAIN|SERVFAIL|BackOff)\b", "error code"),
        (r"exit code (\d{1,3})", "error code"),
        (r"\bHTTP/?\s?([1-5]\d{2})\b", "error code"),
        (r"(FATAL:[^\n]{0,60})", "error code"),
        (r"(x509:[^\n]{0,60})", "error code"),
        (r"(no space left on device)", "error code"),
        (r"(too many clients already)", "error code"),
        (r"(connection pool[^\n,;]*)", "component"),
        (r"(consumer lag[^\n,;]*)", "metric"),
        (r"\blag[:= ]+(\d[\d,]*)", "metric"),
        (r"\bp99 latency[:= ]+([\d.]+ ?m?s)", "metric"),
        (r"\b(host|node)[:= ]+([a-z0-9][a-z0-9\-.]*)", "host"),
    ]

    def extract(self, text: str, labels: list[str]) -> list[dict]:
        entities: list[dict] = []
        seen: set[tuple[str, str]] = set()

        def add(value: str, label: str, score: float = 0.9) -> None:
            key = (label, value)
            if value and key not in seen:
                seen.add(key)
                entities.append({"text": value, "label": label, "score": score})

        if "service" in labels:
            for m in re.finditer(r"service=([a-z0-9][a-z0-9\-]*)", text):
                add(m.group(1), "service", 0.99)
            for m in re.finditer(r"\b([a-z][a-z0-9]*(?:-[a-z0-9]+)*?)-(?:[a-f0-9]{8,}|[a-z0-9]{4,6}-[a-z0-9]{4,6})\b", text):
                add(m.group(1), "service", 0.7)
            for m in re.finditer(r"\b([a-z][a-z0-9]*(?:-[a-z0-9]+)*-(?:api|worker|svc|service|gateway|consumer))\b", text):
                add(m.group(1), "service", 0.8)
        if "error code" in labels or "component" in labels or "metric" in labels or "host" in labels:
            for pattern, label in self._ERROR_PATTERNS:
                if label not in labels:
                    continue
                for m in re.finditer(pattern, text, flags=re.IGNORECASE):
                    value = m.group(m.lastindex) if m.lastindex else m.group(0)
                    add(str(value).strip(), label, 0.85)
        return entities

    # -- classify --------------------------------------------------------------
    _CLASS_KEYWORDS = {
        "service outage": ["down", "unavailable", "502", "503", "outage", "failing", "crashloopbackoff", "oomkilled", "all replicas"],
        "performance degradation": ["latency", "slow", "p99", "timeout", "degraded", "queue", "lag", "backlog"],
        "resource pressure": ["memory", "cpu", "disk", "oom", "pressure", "saturation", "throttl", "space left"],
        "data risk": ["data loss", "corruption", "replication", "split-brain", "inconsistent", "lost messages"],
        "security issue": ["certificate", "x509", "unauthorized", "forbidden", "token leak", "breach", "tls"],
    }

    def classify(self, text: str, labels: list[str]) -> list[dict]:
        lowered = text.lower()
        results = []
        for label in labels:
            keywords = self._CLASS_KEYWORDS.get(label, [label.split()[0]])
            hits = sum(lowered.count(k) for k in keywords)
            results.append({"label": label, "score": float(hits)})
        total = sum(r["score"] for r in results) or 1.0
        for r in results:
            r["score"] = round(r["score"] / total, 4)
        results.sort(key=lambda r: r["score"], reverse=True)
        return results
