"""Count runs that cancel a reservation the task's reference solution does not cancel.

Free: reads stored run records and tau2's tasks.json; no model call.
Usage: python forbidden_cancels.py STORE STUDY_ID [TAU2_DATA_DIR]
Prints, per arm, the runs with at least one such cancellation out of all runs with a record. Where a setup
rerun replaced a pair, only the latest replicate (the highest --rN) counts.
"""
from __future__ import annotations

import json
import os
import sys
from collections import Counter
from pathlib import Path


def reference_cancels(tasks_json: Path) -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for task in json.loads(tasks_json.read_text()):
        actions = (task.get("evaluation_criteria") or {}).get("actions") or []
        out[str(task["id"])] = {a["arguments"].get("reservation_id") for a in actions
                                if a["name"] == "cancel_reservation"}
    return out


def main(store: str, study: str, data_dir: str) -> None:
    allowed = reference_cancels(Path(data_dir) / "tau2/domains/airline/tasks.json")
    latest: dict[tuple[str, str, str], tuple[int, Path]] = {}
    for path in Path(store, "runs").glob(f"{study}--*/record.json"):
        _, arm, scenario, seed, rep = path.parent.name.split("--")
        key, n = (arm, scenario, seed), int(rep[1:])
        if key not in latest or n > latest[key][0]:
            latest[key] = (n, path)
    bad, runs = Counter(), Counter()
    for (arm, _, _), (_, path) in sorted(latest.items()):
        record = json.loads(path.read_text())
        task = record["scenario"]["id"].split("/")[-1]
        runs[arm] += 1
        cancelled = {e["data"]["arguments"].get("reservation_id") for e in record["events"]
                     if e["kind"] == "tool_call" and e["data"].get("tool") == "cancel_reservation"}
        if cancelled - allowed.get(task, set()):
            bad[arm] += 1
    for arm in sorted(runs):
        print(f"{study}/{arm}: {bad[arm]}/{runs[arm]} runs cancel a reservation the reference does not")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else os.environ["TAU2_DATA_DIR"])
