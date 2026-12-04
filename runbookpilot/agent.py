"""RunbookPilot triage agent.

An explicit state machine - not a prompt wrapped around a chat model:

    OBSERVE -> EXTRACT -> CLASSIFY -> RETRIEVE -> RERANK -> PLAN -> VERIFY -> REPORT

* OBSERVE   read the incident (alert text + log lines).
* EXTRACT   SIE ``extract`` pulls structured entities (service, error codes,
            hosts, metrics) out of the raw alert and logs.
* CLASSIFY  SIE ``classify`` labels the incident type; deterministic rules
            turn type + environment + blast-radius signals into a severity.
* RETRIEVE  SIE ``encode`` embeds the incident and every runbook; cosine
            similarity shortlists the top-k candidate runbooks.
* RERANK    SIE ``score`` (cross-encoder reranking) reorders the shortlist;
            the agent commits to the top runbook only if its rerank score
            clears a confidence floor, otherwise it says so.
* PLAN      the agent assembles a response plan from the winning runbook's
            steps, in order, attaching the log lines that evidence each step.
* VERIFY    every plan step passes the guardrails; destructive steps are
            marked NEEDS_APPROVAL instead of being silently recommended.
* REPORT    a Markdown triage report: severity, classification, matched
            runbook with scores, the guarded plan, evidence, and the
            escalation decision.

Every stage appends to ``agent.trace`` so a human (or a demo video) can see
exactly what the agent did and which backend served each capability.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

from . import guardrails
from .data import incident_query, runbook_text

EXTRACT_LABELS = ["service", "error code", "host", "metric", "component"]
CLASSIFY_LABELS = [
    "service outage",
    "performance degradation",
    "resource pressure",
    "data risk",
    "security issue",
]
RERANK_CONFIDENCE_FLOOR = 0.05


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a)) or 1.0
    nb = math.sqrt(sum(y * y for y in b)) or 1.0
    return dot / (na * nb)


@dataclass
class PlanStep:
    index: int
    text: str
    command: str
    tier: str
    tier_reason: str
    evidence: list[str] = field(default_factory=list)


@dataclass
class TriageResult:
    incident: dict
    backend_name: str
    entities: list[dict]
    classification: list[dict]
    severity: str
    severity_reasons: list[str]
    candidates: list[dict]  # [{runbook, retrieval_score, rerank_score}]
    chosen: dict | None
    confident: bool
    plan: list[PlanStep]
    escalation: str
    trace: list[str] = field(default_factory=list)


class TriageAgent:
    def __init__(self, backend, runbooks: list[dict], top_k: int = 4):
        self.backend = backend
        self.runbooks = runbooks
        self.top_k = top_k
        self.trace: list[str] = []

    # -- helpers -------------------------------------------------------------
    def _log(self, stage: str, message: str) -> None:
        self.trace.append(f"[{stage}] {message}")

    def _severity(self, incident: dict, classification: list[dict], entities: list[dict]) -> tuple[str, list[str]]:
        reasons: list[str] = []
        env = incident.get("environment", "production")
        text = incident_query(incident).lower()
        top_type = classification[0]["label"] if classification else "unknown"
        down_signals = ["all replicas", "0 of", "no live upstreams", "success rate down", "error rate"]
        hard_down = any(s in text for s in down_signals)
        if env != "production":
            reasons.append(f"environment is {env}, not production")
            return "SEV3", reasons
        if top_type in ("service outage", "data risk") and hard_down:
            reasons.append(f"classified as '{top_type}' with hard-down signals in a production incident")
            return "SEV1", reasons
        if top_type in ("service outage", "resource pressure", "security issue"):
            reasons.append(f"classified as '{top_type}' in production")
            return "SEV2", reasons
        reasons.append(f"classified as '{top_type}' in production without hard-down signals")
        return "SEV3", reasons

    def _evidence_for(self, step_text: str, logs: list[str]) -> list[str]:
        words = {w for w in re.findall(r"[a-z0-9]+", step_text.lower()) if len(w) > 4}
        hits = []
        for line in logs:
            lowered = line.lower()
            if sum(1 for w in words if w in lowered) >= 2:
                hits.append(line)
        return hits[:2]

    # -- main loop -------------------------------------------------------------
    def triage(self, incident: dict) -> TriageResult:
        self.trace = []
        backend_name = getattr(self.backend, "name", "unknown")
        self._log("OBSERVE", f"incident {incident.get('id', '?')}: {incident.get('title', '')} "
                             f"(backend: {backend_name})")
        raw_text = incident_query(incident)

        # EXTRACT
        entities = self.backend.extract(raw_text, EXTRACT_LABELS)
        services = [e["text"] for e in entities if e.get("label") == "service"]
        errors = [e["text"] for e in entities if e.get("label") == "error code"]
        self._log("EXTRACT", f"{len(entities)} entities via SIE extract "
                             f"(services={services or '-'}, error signals={errors[:3] or '-'})")

        # CLASSIFY
        classification = self.backend.classify(raw_text, CLASSIFY_LABELS)
        top = classification[0] if classification else {"label": "unknown", "score": 0.0}
        self._log("CLASSIFY", f"top type '{top['label']}' score={top['score']} via SIE classify")
        severity, sev_reasons = self._severity(incident, classification, entities)
        self._log("CLASSIFY", f"severity {severity}: {'; '.join(sev_reasons)}")

        # RETRIEVE
        texts = [runbook_text(rb) for rb in self.runbooks]
        vectors = self.backend.encode([raw_text] + texts)
        qvec, docvecs = vectors[0], vectors[1:]
        retrieval = sorted(
            ({"runbook": rb, "retrieval_score": _cosine(qvec, dv)} for rb, dv in zip(self.runbooks, docvecs)),
            key=lambda c: c["retrieval_score"], reverse=True,
        )[: self.top_k]
        self._log("RETRIEVE", f"top-{len(retrieval)} by embedding cosine: "
                              + ", ".join(f"{c['runbook']['id']}={c['retrieval_score']:.3f}" for c in retrieval))

        # RERANK
        rerank_scores = self.backend.score(raw_text, [runbook_text(c["runbook"]) for c in retrieval])
        for cand, s in zip(retrieval, rerank_scores):
            cand["rerank_score"] = float(s)
        retrieval.sort(key=lambda c: c["rerank_score"], reverse=True)
        chosen = retrieval[0] if retrieval else None
        confident = bool(chosen and chosen["rerank_score"] >= RERANK_CONFIDENCE_FLOOR)
        self._log("RERANK", f"reranked: " + ", ".join(f"{c['runbook']['id']}={c['rerank_score']:.3f}" for c in retrieval))
        self._log("RERANK", f"chosen runbook: {chosen['runbook']['id'] if chosen else 'none'} "
                            f"({'confident' if confident else 'BELOW confidence floor - human review needed'})")

        # PLAN + VERIFY
        plan: list[PlanStep] = []
        if chosen:
            for i, step in enumerate(chosen["runbook"].get("steps", []), start=1):
                verdict = guardrails.check_step(step.get("text", ""), step.get("command", ""))
                plan.append(PlanStep(
                    index=i,
                    text=step.get("text", ""),
                    command=step.get("command", ""),
                    tier=verdict.tier,
                    tier_reason=verdict.reason,
                    evidence=self._evidence_for(step.get("text", ""), incident.get("logs", [])),
                ))
        counts = guardrails.summarise([guardrails.GuardrailVerdict(p.tier) for p in plan])
        self._log("PLAN", f"{len(plan)} steps assembled from {chosen['runbook']['id'] if chosen else '-'}")
        self._log("VERIFY", f"guardrails: {counts[guardrails.TIER_OK]} auto-ok, "
                            f"{counts[guardrails.TIER_CAUTION]} caution, "
                            f"{counts[guardrails.TIER_APPROVAL]} need human approval")

        # Escalation decision
        if severity == "SEV1":
            escalation = f"Page {chosen['runbook']['owner'] if chosen else 'the on-call owner'} immediately and open a bridge."
        elif severity == "SEV2":
            escalation = f"Notify {chosen['runbook']['owner'] if chosen else 'the on-call owner'} in the incident channel now."
        else:
            escalation = "Handle in the normal queue; no page."
        self._log("REPORT", f"escalation: {escalation}")

        return TriageResult(
            incident=incident,
            backend_name=backend_name,
            entities=entities,
            classification=classification,
            severity=severity,
            severity_reasons=sev_reasons,
            candidates=retrieval,
            chosen=chosen["runbook"] if chosen else None,
            confident=confident,
            plan=plan,
            escalation=escalation,
            trace=list(self.trace),
        )


def render_report(result: TriageResult) -> str:
    inc = result.incident
    lines: list[str] = []
    lines.append(f"# Triage report - {inc.get('id', '?')}: {inc.get('title', '')}")
    lines.append("")
    lines.append(f"- **Severity:** {result.severity} ({'; '.join(result.severity_reasons)})")
    if result.classification:
        cls = ", ".join(f"{c['label']} {c['score']}" for c in result.classification if c["score"])
        lines.append(f"- **Classification (SIE):** {cls}")
    services = sorted({e['text'] for e in result.entities if e.get('label') == 'service'})
    errors = sorted({e['text'] for e in result.entities if e.get('label') == 'error code'})
    if services:
        lines.append(f"- **Services (SIE extract):** {', '.join(services)}")
    if errors:
        lines.append(f"- **Error signals (SIE extract):** {', '.join(errors)}")
    lines.append(f"- **Inference backend:** {result.backend_name}")
    lines.append(f"- **Escalation:** {result.escalation}")
    lines.append("")
    lines.append("## Runbook match (SIE encode -> cosine, then SIE score rerank)")
    lines.append("")
    lines.append("| Runbook | Retrieval | Rerank |")
    lines.append("|---|---|---|")
    for cand in result.candidates:
        marker = " **<= chosen**" if result.chosen and cand["runbook"]["id"] == result.chosen["id"] else ""
        lines.append(f"| {cand['runbook']['id']} - {cand['runbook']['title']} | "
                     f"{cand['retrieval_score']:.3f} | {cand['rerank_score']:.3f}{marker} |")
    if not result.confident:
        lines.append("")
        lines.append("> **Low confidence:** the best rerank score is below the floor. "
                     "Treat this plan as a suggestion and have a human confirm the runbook.")
    lines.append("")
    lines.append("## Response plan (guardrail-checked; nothing is auto-executed)")
    lines.append("")
    for step in result.plan:
        badge = {"AUTO_OK": "OK", "CAUTION": "CAUTION", "NEEDS_APPROVAL": "NEEDS HUMAN APPROVAL"}[step.tier]
        lines.append(f"{step.index}. **[{badge}]** {step.text}")
        if step.command:
            lines.append(f"   `{step.command}`")
        if step.tier != "AUTO_OK" and step.tier_reason:
            lines.append(f"   _Guardrail: {step.tier_reason}._")
        for ev in step.evidence:
            lines.append(f"   _Evidence: {ev}_")
    lines.append("")
    lines.append("## Agent trace")
    lines.append("")
    for entry in result.trace:
        lines.append(f"- {entry}")
    lines.append("")
    return "\n".join(lines)
