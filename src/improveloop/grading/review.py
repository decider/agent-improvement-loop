"""Review packets: a read-only view of stored runs and their saved checks.

The packet never grades or regrades. It shows a short transcript per run, the
checks as stored, groups keyed by (check, result) that index evidence without
claiming causes, and coverage counts that keep missing and unknown data visible.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from ..records import OutcomeState, RunRecord
from ..store import Store
from ..study.evidence import load_runs

TRANSCRIPT_EVENTS = 40
TEXT_CHARS = 200


def _short(text: str | None, limit: int = TEXT_CHARS) -> str | None:
    if text is None:
        return None
    return text if len(text) <= limit else text[:limit] + "…"


def _transcript(record: RunRecord) -> list[dict[str, Any]]:
    rows = [{"seq": e.seq, "actor": e.actor, "kind": e.kind, "to": e.data.get("to"), "text": _short(e.content)}
            for e in record.events[:TRANSCRIPT_EVENTS]]
    if len(record.events) > TRANSCRIPT_EVENTS:
        rows.append({"omitted_events": len(record.events) - TRANSCRIPT_EVENTS})
    return rows


def build_review(store: Store, run_ids: Sequence[str], *, by: str = "review") -> dict[str, Any]:
    """Build the packet. Records load through ``load_runs``, so reading a held-out run is logged."""
    records = load_runs(store, run_ids, purpose="review packet", by=by)
    runs: list[dict[str, Any]] = []
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    per_check: dict[str, Counter[str]] = {}
    # Every count is present, zero included, so missing and unknown stay visible.
    cov: Counter[str] = Counter(dict.fromkeys(
        ["records_available", "records_unavailable", "evidence_incomplete", "runs_without_checks",
         "current_checks", "stale_checks", *(f"outcome_{s.value}" for s in OutcomeState)], 0))
    for run_id in run_ids:
        record = records.get(run_id)
        if record is None:
            cov["records_unavailable"] += 1
            runs.append({"run_id": run_id, "record": "unavailable", "checks": []})
            continue
        sha = record.record_sha256()
        checks = store.checks(run_id)
        cov["records_available"] += 1
        cov[f"outcome_{record.outcome_state.value}"] += 1
        if not record.evidence_complete:
            cov["evidence_incomplete"] += 1
        if not checks:
            cov["runs_without_checks"] += 1
        rows = []
        for c in checks:
            stale = c.record_sha256 != sha
            cov["stale_checks" if stale else "current_checks"] += 1
            rows.append({**c.model_dump(mode="json"), "stale": stale})
            if stale:
                continue
            per_check.setdefault(c.check, Counter())[c.result] += 1
            groups.setdefault((c.check, c.result), []).append(
                {"run_id": run_id, "event_seqs": list(c.event_seqs), "quote": c.quote, "reason": c.reason})
        runs.append({
            "run_id": run_id, "record": "available", "record_sha256": sha,
            "scenario": record.scenario.model_dump(mode="json"), "seed": record.seed,
            "stop_reason": record.stop_reason.value, "outcome_state": record.outcome_state.value,
            "evidence_complete": record.evidence_complete, "missing_evidence": list(record.missing_evidence),
            "transcript": _transcript(record), "checks": rows,
        })
    graded = {r["run_id"]: {c["check"] for c in r["checks"] if not c["stale"]} for r in runs if r["record"] == "available"}
    checks_cov = {name: {**{k: counts.get(k, 0) for k in ("pass", "fail", "inconclusive")},
                         "missing": sum(1 for names in graded.values() if name not in names)}
                  for name, counts in sorted(per_check.items())}
    return {
        "packet_version": 1,
        "note": "Groups index evidence by (check, result). They do not claim causes. Nothing here was regraded.",
        "coverage": {"runs_requested": len(run_ids), **dict(sorted(cov.items())), "checks": checks_cov},
        "groups": [{"check": k[0], "result": k[1], "count": len(v), "evidence": v} for k, v in sorted(groups.items())],
        "runs": runs,
    }


def _markdown(packet: dict[str, Any]) -> str:
    cov = packet["coverage"]
    out = ["# Review packet", "", packet["note"], "", "## Coverage", ""]
    out += [f"- {k}: {v}" for k, v in cov.items() if k != "checks"]
    if cov["checks"]:
        out += ["", "| check | pass | fail | inconclusive | missing |", "|---|---|---|---|---|"]
        out += [f"| {n} | {c['pass']} | {c['fail']} | {c['inconclusive']} | {c['missing']} |" for n, c in cov["checks"].items()]
    out += ["", "## Groups", ""]
    for g in packet["groups"]:
        out.append(f"### {g['check']} = {g['result']} ({g['count']})")
        for ev in g["evidence"]:
            where = f" events {ev['event_seqs']}" if ev["event_seqs"] else ""
            quote = f' "{_short(ev["quote"], 120)}"' if ev["quote"] else ""
            out.append(f"- {ev['run_id']}{where}{quote}: {ev['reason'] or ''}".rstrip(": "))
        out.append("")
    out += ["## Runs", ""]
    for r in packet["runs"]:
        out.append(f"### {r['run_id']}")
        if r["record"] != "available":
            out += ["", "Record unavailable.", ""]
            continue
        sc = r["scenario"]
        missing = f" (missing: {', '.join(r['missing_evidence'])})" if r["missing_evidence"] else ""
        out += ["", f"Scenario {sc['id']} v{sc['version']}, seed {r['seed']}, stop {r['stop_reason']}, "
                    f"outcome {r['outcome_state']}, evidence {'complete' if r['evidence_complete'] else 'incomplete'}{missing}", ""]
        for row in r["transcript"]:
            if "omitted_events" in row:
                out.append(f"    … {row['omitted_events']} more events")
            else:
                to = f" -> {row['to']}" if row["to"] else ""
                out.append(f"    [{row['seq']}] {row['actor']}{to} {row['kind']}: {row['text'] or ''}")
        out.append("")
        for c in r["checks"]:
            stale = " (stale: cites another record)" if c["stale"] else ""
            out.append(f"- {c['check']} [{c['kind']}] {c['result']}{stale}: {c['reason'] or ''}".rstrip(": "))
        if not r["checks"]:
            out.append("- no checks recorded")
        out.append("")
    return "\n".join(out)


def write_review_packet(store: Store, run_ids: Sequence[str], out_dir: str | Path) -> tuple[Path, Path]:
    """Write review.json and review.md. Refuses to overwrite an existing packet."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    packet = build_review(store, run_ids)
    paths = (out / "review.json", out / "review.md")
    texts = (json.dumps(packet, indent=2, ensure_ascii=False) + "\n", _markdown(packet) + "\n")
    for path, text in zip(paths, texts):
        with path.open("x", encoding="utf-8") as fh:
            fh.write(text)
    return paths
