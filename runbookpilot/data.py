"""Loaders for the bundled sample corpus (runbooks + incidents).

The corpus is synthetic and ships with the repo so the demo runs anywhere.
In production the loaders are the only files that change: point them at a
real runbook store / alert webhook and the agent stays identical.
"""

from __future__ import annotations

import json
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent.parent / "data"


def load_runbooks(path: Path | None = None) -> list[dict]:
    with open(path or DATA_DIR / "runbooks.json", encoding="utf-8") as fh:
        return json.load(fh)


def load_incidents(path: Path | None = None) -> list[dict]:
    with open(path or DATA_DIR / "incidents.json", encoding="utf-8") as fh:
        return json.load(fh)


def runbook_text(runbook: dict) -> str:
    """The retrievable text of a runbook: title + symptoms + body + steps."""
    steps = " ".join(step["text"] for step in runbook.get("steps", []))
    services = " ".join(runbook.get("services", []))
    return f"{runbook['title']}. {runbook.get('symptoms', '')} {runbook.get('body', '')} Services: {services}. Steps: {steps}"


def incident_query(incident: dict) -> str:
    """The retrieval query built from an incident: alert + logs."""
    logs = " ".join(incident.get("logs", []))
    return f"{incident.get('title', '')}. {incident.get('alert', '')} {logs}"
