# Demo script — RunbookPilot (2–3 minutes)

A terminal walkthrough. Everything runs offline with the bundled corpus, so
it can be recorded anywhere. If an `SIE_API_KEY` is configured, the same
commands run against real SIE Serverless and the reports say
`Inference backend: sie-http`.

**Before recording:** terminal at a readable font size, repo cloned,
`cd runbookpilot`. Optional: open `reports/inc-001.md` in an editor for the
closing shot.

---

**[0:00–0:25] The problem (talking head or voiceover over the README)**

> "It's 3 a.m. An alert fires: checkout pods are OOMKilled, errors are
> climbing. The first ten minutes of every incident are the same work —
> extract the facts, pick a severity, find the right runbook, find the first
> safe step. RunbookPilot is an agent that does that first pass in seconds,
> and shows its work."

**[0:25–0:45] What SIE does here (show the README table)**

> "No chat model does the retrieval. Superlinked's SIE serves four narrow
> capabilities behind one API: extraction with GLiNER, classification with
> GLiClass, embeddings with bge-m3, and reranking with a cross-encoder.
> Small models, carved-off tasks, deterministic rules around them."

**[0:45–1:45] The run (terminal)**

```bash
python -m runbookpilot triage inc-001
```

Walk the output top to bottom:

1. **Severity SEV1** — "classified as a service outage with hard-down signals,
   in production. The rule is code, so it's the same answer every time."
2. **Extracted entities** — "SIE pulled `checkout-api`, `OOMKilled`,
   `CrashLoopBackOff`, exit code `137` out of raw alert text and logs."
3. **Runbook table** — "embeddings shortlist four runbooks; the cross-encoder
   rerank commits to `rb-oom`. If the score were below the floor, the agent
   would say 'human review needed' instead of bluffing."
4. **The plan** — "steps in runbook order, each with its evidence log line.
   And step six — `kubectl delete pods --all` — is flagged
   **NEEDS HUMAN APPROVAL**. The agent plans; it never executes, and it never
   lets a destructive command look routine."
5. **Agent trace** — "every stage, logged. OBSERVE, EXTRACT, CLASSIFY,
   RETRIEVE, RERANK, PLAN, VERIFY, REPORT."

**[1:45–2:20] It generalises (terminal)**

```bash
python -m runbookpilot triage --text "ALERT: coredns failing, NXDOMAIN and SERVFAIL everywhere"
python -m runbookpilot selftest
```

> "A free-form alert it has never seen still lands on the DNS runbook. And
> the selftest holds the agent to account: four incidents, four correct
> runbooks. Nine unit tests cover the guardrails, extraction and
> determinism."

**[2:20–2:45] Close (show `reports/` and the GitHub repo)**

> "Point the loaders at a real runbook store, give it an SIE key, and this is
> the first responder on every alert — with the receipts a human needs to
> take over. RunbookPilot: the first ten minutes of the incident, handled."

---

### Finals note (20 Dec)

Finals presentations on **20 December 2026** are only for the 10 finalist
teams (top 5 per track, announced 14–15 Dec). If RunbookPilot is selected,
this script is the presentation: run the same three commands live and answer
questions on the SIE integration and the guardrail design.
