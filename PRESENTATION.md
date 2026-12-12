# RunbookPilot — presentation (9 slides)

Slide deck: [`presentation/RunbookPilot_Presentation.pptx`](presentation/RunbookPilot_Presentation.pptx)
Infer-a-Thon with Superlinked (Geek Room) · Track 2: Agentic Engineering · Solo entry — Agus Safari

This file is the readable text version of the deck (problem, approach,
architecture, demo), so judges can review it directly on GitHub.

---

## 1. Title

**RunbookPilot — an agentic incident-triage copilot powered by Superlinked SIE.**
When an alert fires at 3 a.m., RunbookPilot does the first pass of incident
response in seconds: extract the facts, score the severity, find the right
runbook, and hand the on-call human a guardrail-checked response plan — with
receipts.

## 2. The problem: the first ten minutes of every incident

The same work, every time, under pressure:

- **Dig the facts out.** Error codes, services, hosts and metrics are buried
  in raw alert text and logs.
- **Guess a severity.** SEV1 or SEV3 decides who gets paged — and the call is
  made by a half-awake human.
- **Hunt for the runbook.** The right procedure exists somewhere; finding it
  takes minutes the incident does not have.
- **Find the first safe step.** Runbooks mix routine checks with destructive
  commands; one wrong paste makes the outage worse.

The cost: slow first response, inconsistent severity calls, and risky
improvisation before the right human is even awake.

## 3. Approach: an explicit agent state machine

Not a prompt around a chat wrapper — eight auditable stages:

```
OBSERVE -> EXTRACT -> CLASSIFY -> RETRIEVE -> RERANK -> PLAN -> VERIFY -> REPORT
```

- **EXTRACT / CLASSIFY** — SIE pulls services, error codes, hosts and metrics
  and labels the incident type; deterministic rules turn that into SEV1–SEV4.
- **RETRIEVE / RERANK** — SIE embeddings shortlist runbooks by cosine
  similarity; a cross-encoder commits to one — or honestly reports low
  confidence below a score floor.
- **PLAN / VERIFY** — steps assembled from the winning runbook, each linked
  to the log lines that evidence it, every step passed through safety
  guardrails.
- **REPORT** — a Markdown triage report with the full agent trace; every
  decision is inspectable after the fact.

## 4. Superlinked SIE: four supporting capabilities, one API

Track 2 requires SIE for at least one supporting capability. RunbookPilot
uses four:

| Stage | SIE capability | Endpoint | Model |
|---|---|---|---|
| EXTRACT | Information extraction (NER) | `POST /v1/extract/:model` | `urchade/gliner_multi-v2.1` |
| CLASSIFY | Classification | `POST /v1/extract/:model` (gliclass) | `knowledgator/gliclass-small-v1.0` |
| RETRIEVE | Embeddings for retrieval | `POST /v1/encode/:model` | `BAAI/bge-m3` |
| RERANK | Cross-encoder reranking | `POST /v1/score/:model` | `BAAI/bge-reranker-v2-m3` |

Inference-agnostic by design: the same client runs against SIE Serverless or
a self-hosted `sie-server` unchanged. A deterministic local backend
implementing the same four-method interface keeps the project runnable
end-to-end before a key is configured — labelled as a fallback in every
report, never passed off as the real engine.

## 5. Architecture

Python 3.11+ standard library only — zero dependencies, runs from a fresh
clone.

- `runbookpilot/agent.py` — the triage state machine and report renderer.
- `runbookpilot/sie.py` — the real SIE HTTP client (documented wire format,
  bearer auth) plus the backend factory.
- `runbookpilot/sie_local.py` — offline fallback: hashed TF-IDF embeddings,
  lexical reranking, pattern extraction, keyword classification.
- `runbookpilot/guardrails.py` — destructive / caution step classification
  (`AUTO_OK` · `CAUTION` · `NEEDS_APPROVAL`).
- `runbookpilot/data.py` — corpus loaders; the single seam for a real
  runbook store and alert webhook in production.
- `data/` + `tests/` — 8 synthetic runbooks, 4 synthetic incidents, 9 unit +
  end-to-end tests (retrieval accuracy, extraction, guardrails, determinism).

## 6. Safety: the agent plans, humans execute

Nothing is ever auto-run.

- Every plan step is tiered `AUTO_OK`, `CAUTION`, or `NEEDS HUMAN APPROVAL`.
- Destructive operations (mass delete, purge, session termination, `rm -rf`)
  can never look routine.
- Each step carries the exact log lines that justify it, so the on-call
  human can verify before acting.
- If reranking cannot clear the score floor, the report says "human review
  needed" — an agent that knows when it does not know.
- Severity rules and guardrails are code, not vibes: same incident, same
  severity, same safety flags, every time.

## 7. Demo: three commands, two minutes

Full script in [`DEMO.md`](DEMO.md); everything runs offline with the
bundled corpus.

```bash
python -m runbookpilot triage inc-001
# SEV1, entities extracted (OOMKilled, CrashLoopBackOff, exit 137),
# rb-oom chosen by rerank, 6-step plan, step 6 NEEDS HUMAN APPROVAL

python -m runbookpilot triage --text "ALERT: coredns failing, NXDOMAIN and SERVFAIL everywhere"
# a free-form alert never seen before still lands on the DNS runbook

python -m runbookpilot selftest
# 4 incidents, 4 correct runbooks
```

Generated reports for all four incidents are committed in
[`reports/`](reports/).

## 8. Results: inc-001 end to end

Sample output from the bundled corpus (offline backend; identical flow on
real SIE):

- **Severity: SEV1** — classified "service outage" with hard-down signals in
  production; escalation: page platform-oncall immediately.
- **Runbook match:** `rb-oom` (Pod OOMKilled and memory pressure) —
  retrieval 0.174, rerank 0.220, chosen over `rb-5xx`, `rb-cpu`, `rb-disk`.
- **Plan:** 5 steps OK (memory checks, rollout history, raise limits,
  restart) — step 6, `kubectl delete pods --all -n cache`, flagged
  **NEEDS HUMAN APPROVAL** (mass deletion across a namespace).
- **Quality gates:** selftest 4/4 correct runbook matches; 9/9 unit +
  end-to-end tests passing; identical output on repeated runs.

Original work: agent design, guardrail tiering, evidence-linking, severity
rules, synthetic corpus and all code are original to this entry.

## 9. What is next

- Point `data.py` at a real runbook store and an alert webhook; set
  `SIE_API_KEY` and the genuine SIE models take over with zero agent-code
  changes.
- Postmortem drafting from the triage report and agent trace.
- Alert deduplication by embedding clustering, so one outage pages once.
- Owner routing from historical incident outcomes — the right team, first
  time.

RunbookPilot: the first ten minutes of the incident, handled — with the
receipts a human needs to take over. Thank you.
