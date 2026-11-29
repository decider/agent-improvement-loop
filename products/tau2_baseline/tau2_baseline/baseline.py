"""Run tau2's built-in agent on airline tasks with real models. THIS SPENDS MONEY.

    python -m tau2_baseline.baseline --agent-model anthropic/claude-haiku-5-5 \\
        --tasks 1,3,5,8,11 --max-cost 0.50 --store runs/tau2-baseline

The user simulator uses the owner's pinned model (levers.yaml). Runs without
the needed keys are refused before any model call. Each record goes to the
store; the summary keeps unknown cost unknown.
"""

from __future__ import annotations

import argparse
import sys
import uuid

from improveloop import Limits, ModelRoute, RunRequest
from improveloop.store import Store

from .product import Tau2Product, scenario_id


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--agent-model", required=True, help="LiteLLM model string for the agent")
    parser.add_argument("--transport", choices=["api", "local"], default="api")
    parser.add_argument("--api-base", help="endpoint for a local or self-hosted model")
    parser.add_argument("--tasks", help="comma-separated airline task ids (default: the first --count dev tasks)")
    parser.add_argument("--count", type=int, default=5)
    parser.add_argument("--seed", type=int, default=300)
    parser.add_argument("--max-steps", type=int, default=None)
    parser.add_argument("--max-cost", type=float, default=None, help="USD limit per run")
    parser.add_argument("--store", required=True, help="improveloop store folder for the records")
    args = parser.parse_args(argv)

    product = Tau2Product()
    pin = product.levers().model_pins["user"]
    scenarios = product.scenarios()
    if args.tasks:
        wanted = {scenario_id(t.strip()) for t in args.tasks.split(",")}
        chosen = [s for s in scenarios if s.id in wanted]
    else:
        chosen = [s for s in scenarios if s.split == "dev"][: args.count]
    options = {"api_base": args.api_base} if args.api_base else {}
    routes = (ModelRoute(role="agent", transport=args.transport, model=args.agent_model, options=options),
              ModelRoute(role="user", transport="api", model=pin))
    store = Store(args.store)
    batch = uuid.uuid4().hex[:8]
    known, unknown = 0.0, 0
    for scenario in chosen:
        record = product.run(RunRequest(
            run_id=f"baseline-{batch}-{scenario.id.split('/')[-1]}", scenario=scenario, seed=args.seed,
            routes=routes, limits=Limits(max_steps=args.max_steps, max_cost_usd=args.max_cost)))
        store.put_record(record)
        checks = {c.name: c.result for c in record.product_checks}
        for u in record.usage:
            if u.cost_usd is None:
                unknown += 1
            else:
                known += u.cost_usd
        print(f"{scenario.id:<18} stop={record.stop_reason.value:<20} reward={checks.get('reward', '-'):<12} "
              f"calls={sum(u.calls or 0 for u in record.usage):<3} run={record.run_id}")
        if record.stop_reason.value == "refused_before_start":
            print(f"  refused: {record.events[0].content}")
            return 2
    print(f"known cost ${known:.4f}; {unknown} usage row(s) with unknown cost")
    return 0


if __name__ == "__main__":
    sys.exit(main())
