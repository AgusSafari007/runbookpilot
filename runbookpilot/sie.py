"""Superlinked SIE (Superlinked Inference Engine) access layer.

RunbookPilot talks to SIE through one small interface with four capabilities:

    encode(texts)            -> dense vectors        (POST /v1/encode/:model)
    score(query, texts)      -> reranking scores     (POST /v1/score/:model)
    extract(text, labels)    -> entities             (POST /v1/extract/:model)
    classify(text, labels)   -> label scores         (POST /v1/extract/:model, gliclass)

Two backends implement that interface:

* ``HttpSIEClient`` - the genuine SIE HTTP API, exactly as documented at
  https://superlinked.com/docs/reference/api . It works against
  SIE Serverless (https://api.superlinked.com, needs ``SIE_API_KEY``) or a
  self-hosted ``sie-server`` (e.g. http://localhost:8080, no key needed).
* ``LocalSIEBackend`` (sie_local.py) - a deterministic, offline stand-in that
  implements the *same* interface so the demo and tests run anywhere with no
  key and no network. It is a fallback, not a mock of the wire protocol: swap
  it for the real server by setting two environment variables (see
  .env.example) and no agent code changes.

``get_backend()`` picks the backend: SIE when ``SIE_API_KEY`` is set or
``SIE_BASE_URL`` points at a reachable server, otherwise the local backend.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass, field

DEFAULT_BASE_URL = "https://api.superlinked.com"
DEFAULT_ENCODE_MODEL = "BAAI/bge-m3"
DEFAULT_SCORE_MODEL = "BAAI/bge-reranker-v2-m3"
DEFAULT_EXTRACT_MODEL = "urchade/gliner_multi-v2.1"
DEFAULT_CLASSIFY_MODEL = "knowledgator/gliclass-small-v1.0"


@dataclass
class SIEConfig:
    base_url: str = DEFAULT_BASE_URL
    api_key: str | None = None
    encode_model: str = DEFAULT_ENCODE_MODEL
    score_model: str = DEFAULT_SCORE_MODEL
    extract_model: str = DEFAULT_EXTRACT_MODEL
    classify_model: str = DEFAULT_CLASSIFY_MODEL
    timeout: float = 30.0

    @classmethod
    def from_env(cls) -> "SIEConfig":
        return cls(
            base_url=os.environ.get("SIE_BASE_URL", DEFAULT_BASE_URL).rstrip("/"),
            api_key=os.environ.get("SIE_API_KEY") or None,
            encode_model=os.environ.get("SIE_ENCODE_MODEL", DEFAULT_ENCODE_MODEL),
            score_model=os.environ.get("SIE_SCORE_MODEL", DEFAULT_SCORE_MODEL),
            extract_model=os.environ.get("SIE_EXTRACT_MODEL", DEFAULT_EXTRACT_MODEL),
            classify_model=os.environ.get("SIE_CLASSIFY_MODEL", DEFAULT_CLASSIFY_MODEL),
        )


class SIEError(RuntimeError):
    """Raised when an SIE server call fails."""


class HttpSIEClient:
    """Client for the real Superlinked Inference Engine HTTP API.

    Wire format follows the official SIE HTTP API reference: JSON in/out via
    ``Accept: application/json`` (SIE defaults to msgpack; JSON is the
    documented negotiation), bearer auth via ``SIE_API_KEY`` when present.
    """

    name = "sie-http"

    def __init__(self, config: SIEConfig | None = None):
        self.config = config or SIEConfig.from_env()

    # -- transport ---------------------------------------------------------
    def _request(self, method: str, path: str, payload: dict | None = None) -> dict:
        url = f"{self.config.base_url}{path}"
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Content-Type", "application/json")
        req.add_header("Accept", "application/json")
        if self.config.api_key:
            req.add_header("Authorization", f"Bearer {self.config.api_key}")
        try:
            with urllib.request.urlopen(req, timeout=self.config.timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise SIEError(f"SIE {method} {path} failed: {exc}") from exc

    def healthy(self) -> bool:
        try:
            self._request("GET", "/v1/models")
            return True
        except SIEError:
            return False

    # -- capabilities ------------------------------------------------------
    def encode(self, texts: list[str]) -> list[list[float]]:
        payload = {
            "items": [{"id": f"item-{i}", "text": t} for i, t in enumerate(texts)],
            "params": {"output_types": ["dense"]},
        }
        resp = self._request("POST", f"/v1/encode/{self.config.encode_model}", payload)
        vectors: list[list[float]] = []
        for item in resp.get("items", []):
            dense = item.get("dense") or {}
            vectors.append([float(v) for v in dense.get("values", [])])
        if len(vectors) != len(texts):
            raise SIEError(f"SIE encode returned {len(vectors)} vectors for {len(texts)} texts")
        return vectors

    def score(self, query: str, texts: list[str]) -> list[float]:
        payload = {
            "query": {"text": query},
            "items": [{"id": f"item-{i}", "text": t} for i, t in enumerate(texts)],
        }
        resp = self._request("POST", f"/v1/score/{self.config.score_model}", payload)
        scores = [0.0] * len(texts)
        for entry in resp.get("scores", []):
            item_id = entry.get("item_id") or ""
            if item_id.startswith("item-"):
                idx = int(item_id.split("-", 1)[1])
                if 0 <= idx < len(scores):
                    scores[idx] = float(entry.get("score", 0.0))
        return scores

    def extract(self, text: str, labels: list[str]) -> list[dict]:
        payload = {"items": [{"id": "item-0", "text": text}], "params": {"labels": labels}}
        resp = self._request("POST", f"/v1/extract/{self.config.extract_model}", payload)
        items = resp.get("items", [])
        if not items:
            return []
        return list(items[0].get("entities", []))

    def classify(self, text: str, labels: list[str]) -> list[dict]:
        payload = {
            "items": [{"id": "item-0", "text": text}],
            "params": {"labels": labels, "options": {"overflow_policy": "truncate_text"}},
        }
        resp = self._request("POST", f"/v1/extract/{self.config.classify_model}", payload)
        items = resp.get("items", [])
        if not items:
            return []
        return list(items[0].get("classifications", []))


@dataclass
class BackendChoice:
    backend: object
    reason: str = field(default="")


def get_backend(verbose: bool = True) -> BackendChoice:
    """Return the SIE backend to use, per environment configuration.

    * ``RUNBOOKPILOT_BACKEND=local`` forces the offline backend.
    * ``RUNBOOKPILOT_BACKEND=sie`` forces SIE (errors if unreachable).
    * default (``auto``): SIE when a key is configured or a non-default base
      URL answers ``GET /v1/models``; otherwise the local backend.
    """
    from .sie_local import LocalSIEBackend

    mode = os.environ.get("RUNBOOKPILOT_BACKEND", "auto").lower()
    config = SIEConfig.from_env()
    if mode == "local":
        return BackendChoice(LocalSIEBackend(), "forced by RUNBOOKPILOT_BACKEND=local")
    client = HttpSIEClient(config)
    configured = bool(config.api_key) or config.base_url != DEFAULT_BASE_URL
    if mode == "sie" or (mode == "auto" and configured):
        if client.healthy():
            return BackendChoice(client, f"SIE reachable at {config.base_url}")
        if mode == "sie":
            raise SIEError(
                f"RUNBOOKPILOT_BACKEND=sie but SIE is not reachable at {config.base_url}. "
                "Check SIE_BASE_URL / SIE_API_KEY (see .env.example)."
            )
        if verbose:
            print(f"[runbookpilot] SIE at {config.base_url} unreachable - using local fallback backend.")
        return BackendChoice(LocalSIEBackend(), "SIE configured but unreachable; local fallback")
    return BackendChoice(
        LocalSIEBackend(),
        "no SIE_API_KEY / SIE_BASE_URL configured; local fallback (set them to use real SIE)",
    )
