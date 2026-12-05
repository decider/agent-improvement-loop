"""Retrospective integration: the combined change of several promotions, measured head to head (since 2026-12-05).

Each promotion was decided on its own integration study, one step after another. A retrospective
integration measures the whole chain in one paired comparison on the original (root) scenarios: the
control reverts every key the promotions changed (``base_config``), the treatment is the current product
(the latest promoted value of each key, ``delta``).

Before any run, ``retrospective_problems`` refuses the design unless the cited promotion records exist,
form an unbroken chain (each one's candidate revision is the next one's product revision) that ends at
the current product revision, and the delta is exactly the union of the deltas of the A/B studies they
integrated, a later promotion's value winning. The control's values are the design's own claim: the
loop cannot rebuild an earlier revision's config, so the design cites where they come from.

It is decided by the A/B rule (lower bound above zero and the mean at least ``min_effect``) and its
verdict never backs a promotion (``promotion.promote``): what it measures is already in the product.
"""

from __future__ import annotations

from typing import Any

from ..store import Store
from .design import StudyDesign, load_design
from .promotion import promotions


def retrospective_problems(store: Store, design: StudyDesign, *, revision: str | None) -> list[str]:
    """Refusals for a retrospective integration; empty for every other design."""
    if not design.retrospective:
        return []
    records = {p.sha256(): p for p in promotions(store)}
    problems = [f"retrospective {sha}: no promotion record with this sha256 in the findings log"
                for sha in design.retrospective if sha not in records]
    if problems:
        return problems
    chain = [records[sha] for sha in design.retrospective]
    for earlier, later in zip(chain, chain[1:]):
        if earlier.candidate_revision != later.product_revision:
            problems.append(f"the promotions do not chain: one adopts {earlier.candidate_revision}, the next was "
                            f"decided on {later.product_revision}")
    if chain[-1].candidate_revision != revision:
        problems.append(f"the last promotion adopts {chain[-1].candidate_revision}, not the current product "
                        f"revision {revision}")
    expected: dict[str, Any] = {}
    for record in chain:
        if not record.integrates:
            problems.append("a promotion recorded before 2026-12-01 names no integrated A/B studies; its delta "
                            "cannot be checked")
            continue
        for sid in record.integrates:
            try:
                ab, _ = load_design(store, sid)
            except (OSError, KeyError, ValueError) as exc:
                problems.append(f"integrated study {sid}: its design cannot be read ({exc})")
                continue
            expected.update(ab.delta)
    if not problems and expected != dict(design.delta):
        missing = sorted(k for k in expected if k not in design.delta)
        extra = sorted(k for k in design.delta if k not in expected)
        changed = sorted(k for k in expected if k in design.delta and design.delta[k] != expected[k])
        problems.append(f"the delta is not the promoted change: missing {missing}, extra {extra}, values that "
                        f"differ from the latest promoted ones {changed}")
    for key in design.delta:
        if key in design.base_config and design.base_config[key] == design.delta[key]:
            problems.append(f"base_config sets {key} to its promoted value; the control must revert it")
    return problems
