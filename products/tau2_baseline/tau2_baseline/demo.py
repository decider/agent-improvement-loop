"""Run airline tasks end to end with scripted participants: no model call, no key.

    python -m tau2_baseline.demo                     # tasks 8 and 11, oracle and noop
    python -m tau2_baseline.demo --tasks 8,11,14 --store runs/demo
    python -m tau2_baseline.demo --fetch             # download the pinned data first

Each run returns a RunRecord; the demo re-validates it, prints one line per
run, and with --store writes it to an improveloop Store.
"""

from __future__ import annotations

import argparse
import sys

from improveloop import ModelRoute, RunRecord, RunRequest
from improveloop.store import Store

from . import data
from .product import Tau2Product, scenario_id

DEFAULT_TASKS = ("8", "11")  # a booking and a flight change; both change the database
USER = ModelRoute(role="user", transport="scripted", model="scripted/user")


def scripted_request(scenario, script: str, run_id: str) -> RunRequest:
    return RunRequest(run_id=run_id, scenario=scenario, seed=0,
                      routes=(ModelRoute(role="agent", transport="scripted", model=f"scripted/{script}"), USER))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--tasks", default=",".join(DEFAULT_TASKS), help="comma-separated airline task ids")
    parser.add_argument("--scripts", default="oracle,noop", help="agent scripts to run on each task")
    parser.add_argument("--store", help="write records to this improveloop store folder")
    parser.add_argument("--fetch", action="store_true", help="download the pinned tau2 data if missing")
    args = parser.parse_args(argv)

    if data.problems(data.locate()):
        if not args.fetch:
            print(f"tau2 data missing in {data.locate()}; rerun with --fetch or run: python -m tau2_baseline.data fetch")
            return 2
        data.fetch()

    product = Tau2Product()
    scenarios = {s.id: s for s in product.scenarios()}
    store = Store(args.store) if args.store else None
    failures = 0
    print(f"product {product.name} revision {product.revision()}")
    for tid in args.tasks.split(","):
        scenario = scenarios.get(scenario_id(tid.strip()))
        if scenario is None:
            print(f"no task {tid!r}")
            failures += 1
            continue
        for script in args.scripts.split(","):
            record = product.run(scripted_request(scenario, script, f"demo-{tid}-{script}"))
            RunRecord.model_validate(record.model_dump(mode="json"))  # round-trips the frozen schema
            checks = {c.name: c.result for c in record.product_checks}
            spent = sum(u.cost_usd or 0.0 for u in record.usage)
            print(f"{scenario.id:<18} {scenario.split:<7} {script:<6} stop={record.stop_reason.value:<20} "
                  f"reward={checks.get('reward', '-'):<12} db_match={checks.get('db_match', '-'):<12} "
                  f"events={len(record.events):<3} cost=${spent:.2f} sha={record.record_sha256()[:12]}")
            if record.stop_reason.value != "completed" or not record.evidence_complete:
                failures += 1
            if store is not None:
                store.put_record(record)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
