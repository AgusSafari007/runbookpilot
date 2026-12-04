"""RunbookPilot command line.

Usage:
    python -m runbookpilot demo                 # triage every bundled incident
    python -m runbookpilot triage inc-001       # triage one incident by id
    python -m runbookpilot triage --text "..."  # triage a free-form alert
    python -m runbookpilot selftest             # end-to-end check on the corpus

Reports are printed to stdout and, for demo/triage, written to reports/.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .agent import TriageAgent, render_report
from .data import load_incidents, load_runbooks
from .sie import get_backend

REPORTS_DIR = Path(__file__).resolve().parent.parent / "reports"


def _agent() -> TriageAgent:
    choice = get_backend()
    print(f"[runbookpilot] backend: {choice.backend.name} ({choice.reason})", file=sys.stderr)
    return TriageAgent(choice.backend, load_runbooks())


def _emit(agent: TriageAgent, incident: dict, write_file: bool = True) -> str:
    result = agent.triage(incident)
    report = render_report(result)
    print(report)
    if write_file:
        REPORTS_DIR.mkdir(exist_ok=True)
        path = REPORTS_DIR / f"{incident.get('id', 'adhoc')}.md"
        path.write_text(report, encoding="utf-8")
        print(f"[runbookpilot] report written to {path}", file=sys.stderr)
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="runbookpilot", description="Agentic incident triage with Superlinked SIE")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("demo", help="triage every bundled incident")
    p_triage = sub.add_parser("triage", help="triage one incident")
    p_triage.add_argument("incident_id", nargs="?", help="incident id from data/incidents.json")
    p_triage.add_argument("--text", help="free-form alert text to triage instead")
    sub.add_parser("selftest", help="verify retrieval accuracy on the bundled corpus")

    args = parser.parse_args(argv)
    incidents = load_incidents()

    if args.command == "demo":
        agent = _agent()
        for incident in incidents:
            _emit(agent, incident)
        return 0

    if args.command == "triage":
        agent = _agent()
        if args.text:
            incident = {"id": "adhoc", "title": "ad-hoc alert", "alert": args.text,
                        "environment": "production", "logs": []}
            _emit(agent, incident)
            return 0
        match = next((i for i in incidents if i["id"] == args.incident_id), None)
        if match is None:
            print(f"unknown incident id: {args.incident_id} (known: {[i['id'] for i in incidents]})", file=sys.stderr)
            return 2
        _emit(agent, match)
        return 0

    if args.command == "selftest":
        agent = _agent()
        failures = 0
        for incident in incidents:
            result = agent.triage(incident)
            expected = incident.get("expected_runbook_id")
            got = result.chosen["id"] if result.chosen else None
            ok = got == expected and result.confident
            print(f"{incident['id']}: expected {expected}, got {got}, confident={result.confident} -> {'PASS' if ok else 'FAIL'}")
            failures += 0 if ok else 1
        print(f"selftest: {len(incidents) - failures}/{len(incidents)} passed")
        return 1 if failures else 0

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
