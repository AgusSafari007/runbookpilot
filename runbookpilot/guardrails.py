"""Safety guardrails for generated response plans.

RunbookPilot never executes anything. It *plans*. Even so, a plan that
cheerfully recommends ``rm -rf`` or purging a queue is a bad plan, so every
candidate step passes through these guardrails before it reaches the report:

* ``NEEDS_APPROVAL`` - destructive or irreversible operations (delete, drop,
  purge, terminate sessions, rm -rf, ...). The step stays in the plan but is
  clearly marked as requiring a human's explicit approval, with the reason.
* ``CAUTION`` - high-blast-radius but reversible operations (rollbacks,
  cluster-wide restarts). Marked so the responder slows down.
* ``AUTO_OK`` - read-only diagnostics and ordinary, reversible mitigations.

The same classification idea maps onto SIE in production: a gliclass model
served by SIE can classify step text into these tiers (see the agent's
classification stage); the deterministic rules here are the offline floor
that always runs, including in front of the model.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

TIER_OK = "AUTO_OK"
TIER_CAUTION = "CAUTION"
TIER_APPROVAL = "NEEDS_APPROVAL"

_DESTRUCTIVE = [
    (r"\bdelete\b.*\b(--all|namespace|pods --all)\b", "mass deletion across a namespace"),
    (r"\brm\s+-rf\b", "recursive forced file deletion"),
    (r"\b(drop|truncate)\s+(table|database|schema)\b", "irreversible data destruction"),
    (r"\bpurge\b", "purging discards data permanently"),
    (r"\b--delete\b.*\btopic\b", "deleting a Kafka topic discards its messages"),
    (r"pg_terminate_backend", "forcibly terminating database sessions"),
    (r"\bkill\s+-9\b", "forced process kill"),
    (r"\bformat\b.*\b(disk|volume)\b", "formatting destroys data"),
]

_CAUTION = [
    (r"\brollout undo\b|\brollback\b", "rollback changes production state; verify the target revision first"),
    (r"\bscale\b.*--replicas=0\b", "scaling to zero takes the service down"),
    (r"\brestart\b.*\b(coredns|ingress|gateway)\b", "restarting shared infrastructure affects every service"),
]


@dataclass
class GuardrailVerdict:
    tier: str
    reason: str = ""


def check_step(text: str, command: str = "") -> GuardrailVerdict:
    haystack = f"{text} {command}".lower()
    for pattern, reason in _DESTRUCTIVE:
        if re.search(pattern, haystack):
            return GuardrailVerdict(TIER_APPROVAL, reason)
    for pattern, reason in _CAUTION:
        if re.search(pattern, haystack):
            return GuardrailVerdict(TIER_CAUTION, reason)
    return GuardrailVerdict(TIER_OK)


def summarise(verdicts: list[GuardrailVerdict]) -> dict[str, int]:
    counts = {TIER_OK: 0, TIER_CAUTION: 0, TIER_APPROVAL: 0}
    for v in verdicts:
        counts[v.tier] = counts.get(v.tier, 0) + 1
    return counts
