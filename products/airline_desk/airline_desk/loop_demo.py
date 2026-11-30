"""Print what the free demo found: each study's logged verdict and per-arm summaries.

    python -m airline_desk.loop_demo runs/demo

Reads the store that ``make demo`` wrote; runs and regrades nothing. Exits 1 if
a decision is not the expected one (A/A no_effect, real fix promote, placebo
no_effect or reject), so the demo doubles as a smoke test of the whole loop.
"""

from __future__ import annotations

import sys
from pathlib import Path

from improveloop.store import Store
from improveloop.study.summary import summarize_runs
from improveloop.study.verdict import official_verdicts

EXPECTED: dict[str, tuple[str, ...]] = {
    "desk-aa-weak": ("no_effect",),
    "desk-ab-fix": ("promote",),
    "desk-ab-placebo": ("no_effect", "reject"),
}
TITLES = {
    "desk-aa-weak": "A/A, weak triage prompt against itself",
    "desk-ab-fix": "A/B, weak triage prompt -> real fix",
    "desk-ab-placebo": "A/B, weak triage prompt -> placebo",
}


def report(root: str | Path, expected: dict[str, tuple[str, ...]] = EXPECTED) -> tuple[str, bool]:
    store = Store(root)
    latest = official_verdicts(store)  # each study's first logged verdict, which stands
    lines, ok = [], True
    for study_id, wanted in expected.items():
        v = latest.get(study_id)
        lines.append(f"== {study_id}: {TITLES.get(study_id, '')}")
        if v is None:
            lines.append("   no verdict logged")
            ok = False
            continue
        good = v.decision in wanted
        ok &= good
        lines.append(f"   decision: {v.decision} ({'; '.join(v.reasons)})  "
                     f"[{'as expected' if good else 'EXPECTED ' + ' or '.join(wanted)}]")
        if v.pairs_required is not None:
            lines.append(f"   power: min_effect {v.min_effect:g} needs {v.pairs_required} known pairs "
                         f"(A/A {v.power_baseline}); {v.n} known")
        pairs = {k: n for k, n in v.counts.items() if n}
        lines.append(f"   pairs: {pairs}; mean paired difference {v.mean_diff:+.3f}, "
                     f"{v.confidence:.0%} interval [{v.ci_low:.3f}, {v.ci_high:.3f}], noise band {v.noise_band}"
                     if v.mean_diff is not None else f"   pairs: {pairs}")
        arms: dict[str, list[str]] = {}
        for e in store.index(study_id):
            ids = arms.setdefault(e.arm, [])
            if e.run_id not in ids:  # an index may list a run more than once
                ids.append(e.run_id)
        for arm, ids in sorted(arms.items()):
            s = summarize_runs(store, ids, check=v.primary_check, numeric_check=None, floor=v.sample_floor,
                               label=arm)
            lines.append(f"   {arm:<9} {s.passed}/{s.known} passed {s.check}; unknown {s.unknown}, "
                         f"censored {s.censored}, invalid {s.invalid_setup}; cost ${s.cost_known_usd:.2f} known, "
                         f"{s.cost_unknown_runs} unknown")
    return "\n".join(lines), ok


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    root = args[0] if args else "runs/demo"
    text, ok = report(root)
    print(text)
    print("All three decisions are as expected." if ok else "Some decisions are not the expected ones.")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
