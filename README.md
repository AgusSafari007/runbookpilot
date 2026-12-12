# RunbookPilot — an agentic incident-triage copilot

**Infer-a-Thon with Superlinked (Geek Room) · Track 2: Agentic Engineering · Solo entry by Agus Safari**

> When an alert fires at 3 a.m., the first ten minutes are always the same:
> read the alert, dig the error codes out of the logs, guess a severity, hunt
> for the right runbook, and skim it for the first safe step. RunbookPilot is
> an agent that does exactly that first pass — in seconds, with receipts.

RunbookPilot ingests an incident (alert text + log lines), extracts the
structured facts, classifies and severity-scores it, retrieves and reranks
the team's runbooks, and assembles a **guardrail-checked response plan**:
every step is evidence-linked, and destructive steps are flagged
`NEEDS HUMAN APPROVAL` instead of being silently recommended. The agent
plans; humans execute. Nothing is ever auto-run.

**For judges:** slide deck (9 slides) in
[`presentation/RunbookPilot_Presentation.pptx`](presentation/RunbookPilot_Presentation.pptx),
readable text version in [`PRESENTATION.md`](PRESENTATION.md), 2–3 minute
demo walkthrough in [`DEMO.md`](DEMO.md), and generated sample reports in
[`reports/`](reports/).

## How Superlinked SIE is used (four capabilities)

All inference goes through Superlinked's **SIE (Superlinked Inference
Engine)** HTTP API — the agent never talks to a chat model for these jobs:

| Stage | SIE capability | Endpoint | Default model |
|---|---|---|---|
| EXTRACT | information extraction (NER) | `POST /v1/extract/:model` | `urchade/gliner_multi-v2.1` |
| CLASSIFY | classification | `POST /v1/extract/:model` (gliclass) | `knowledgator/gliclass-small-v1.0` |
| RETRIEVE | embeddings for retrieval | `POST /v1/encode/:model` | `BAAI/bge-m3` |
| RERANK | cross-encoder reranking | `POST /v1/score/:model` | `BAAI/bge-reranker-v2-m3` |

The client (`runbookpilot/sie.py`) implements the documented SIE wire format
(JSON negotiation, bearer auth) and works against **SIE Serverless**
(`https://api.superlinked.com`) or a **self-hosted `sie-server`** — the same
code, two environment variables.

### Running without an SIE key (offline fallback)

SIE Serverless needs a personal `SIE_API_KEY` from the Superlinked console
(sign-up is a human step; see `.env.example`). So that the project is fully
runnable from a fresh clone, `runbookpilot/sie_local.py` provides a
deterministic **local backend implementing the same four-method interface**
(hashed TF-IDF embeddings, lexical reranking, pattern extraction, keyword
classification). It is a fallback, clearly labelled in every report — never
passed off as the real engine. Configure a key and the genuine SIE models
take over with zero agent-code changes.

## The agent

An explicit state machine, not a prompt around a chat wrapper:

```
OBSERVE -> EXTRACT -> CLASSIFY -> RETRIEVE -> RERANK -> PLAN -> VERIFY -> REPORT
```

* **OBSERVE** — read the incident.
* **EXTRACT** — SIE pulls services, error codes, hosts and metrics from raw text.
* **CLASSIFY** — SIE labels the incident type; deterministic rules combine
  type + environment + blast-radius signals into SEV1–SEV4.
* **RETRIEVE** — SIE embeddings + cosine similarity shortlist top-k runbooks.
* **RERANK** — SIE cross-encoder scores the shortlist; below a confidence
  floor the agent says so instead of bluffing.
* **PLAN** — steps assembled from the winning runbook, each linked to the log
  lines that evidence it.
* **VERIFY** — guardrails tier every step `AUTO_OK` / `CAUTION` /
  `NEEDS_APPROVAL` (delete/purge/terminate/`rm -rf` can never slip through
  as a routine recommendation).
* **REPORT** — a Markdown triage report with the full agent trace.

## Quick start

No dependencies — Python 3.11+ standard library only.

```bash
git clone https://github.com/AgusSafari007/runbookpilot
cd runbookpilot

python -m runbookpilot demo          # triage all 4 bundled incidents -> reports/
python -m runbookpilot triage inc-001
python -m runbookpilot triage --text "ALERT: pods OOMKilled, exit code 137, service=checkout-api"
python -m runbookpilot selftest      # corpus accuracy check (4/4)
python -m unittest discover -s tests # 9 unit + end-to-end tests
```

### Use real SIE

```bash
cp .env.example .env   # then set SIE_API_KEY (Serverless) or SIE_BASE_URL (self-hosted)
set -a; source .env; set +a
python -m runbookpilot demo   # reports now show "Inference backend: sie-http"
```

Self-hosting instead of Serverless (SIE is Apache-2.0 open source):

```bash
docker run -p 8080:8080 ghcr.io/superlinked/sie-server:latest-cpu-default
export SIE_BASE_URL=http://localhost:8080   # no key needed locally
```

## Sample output (inc-001, offline backend)

![RunbookPilot demo: triage inc-001 and selftest output](docs/screenshot-demo.png)

```
# Triage report - inc-001: checkout-api pods OOMKilled, checkout errors rising
- Severity: SEV1 (service outage with hard-down signals in production)
- Classification (SIE): service outage 0.57, resource pressure 0.43
- Services (SIE extract): checkout-api
- Error signals (SIE extract): 137, CrashLoopBackOff, OOMKilled
- Escalation: Page platform-oncall immediately and open a bridge.
Runbook match: rb-oom (retrieval 0.174, rerank 0.220) <= chosen
Plan: 5 steps OK, step 6 "kubectl delete pods --all -n cache" -> NEEDS HUMAN APPROVAL
```

Full generated reports for all four incidents are in [`reports/`](reports/).

## Repository layout

```
runbookpilot/
  sie.py         # SIE HTTP client (real API) + backend factory
  sie_local.py   # offline fallback implementing the same interface
  agent.py       # the triage state machine + report renderer
  guardrails.py  # destructive/caution step classification
  data.py        # corpus loaders (the only production integration point)
  cli.py         # demo / triage / selftest commands
data/            # 8 synthetic runbooks, 4 synthetic incidents
tests/           # retrieval accuracy, extraction, guardrails, determinism
reports/         # generated triage reports from the demo run
presentation/    # 9-slide deck (problem, approach, architecture, demo)
PRESENTATION.md  # readable text version of the deck
DEMO.md          # 2-3 minute demo walkthrough script
docs/            # demo screenshot
```

## Why this design

* **Carve off tasks, not models.** Extraction, classification, retrieval and
  reranking are narrow jobs; SIE serves exactly those with small open models
  behind one API — cheaper and more predictable than sending everything to a
  frontier chat model.
* **Determinism where it matters.** Severity rules and guardrails are code,
  not vibes: the same incident always gets the same severity and the same
  safety flags, and every decision appears in the agent trace.
* **Honest confidence.** If reranking can't clear the floor, the report says
  "human review needed" — an agent that knows when it doesn't know.

## Limitations & next steps

* The bundled corpus is synthetic (8 runbooks / 4 incidents); `data.py` is the
  seam for a real runbook store and an alert webhook.
* The offline fallback approximates SIE quality for demo purposes; production
  runs should use SIE Serverless or a self-hosted `sie-server`.
* Next: postmortem drafting from the triage report, alert deduplication by
  embedding clustering, and owner routing from historical incident outcomes.

## License

MIT
