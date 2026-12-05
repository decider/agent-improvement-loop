"""Integration: a no-harm check of promoted A/B winners on the whole parent cohort (since 2026-12-01).

Each A/B proves its gain on its own target cases. An integration study bundles the deltas of one or
more promoted A/Bs and runs them on the original (root) scenarios, to check that the bundle does not
lose more than ``harm_margin`` elsewhere and that the winners do not interfere with each other.

Before any run, ``integration_problems`` refuses an integration unless every study it ``integrates``
has an official logged ``promote`` verdict on the same product revision and grader version, and its
delta equals the union of their deltas (a key two studies set to different values is refused).
"""

from __future__ import annotations

from typing import Any

from ..store import Store
from .baseline import grader_version_of, official_heads
from .design import StudyDesign, load_design


def union_delta(deltas: dict[str, dict[str, Any]]) -> tuple[dict[str, Any], list[str]]:
    """The union of several studies' deltas (study id -> delta), and one problem per conflicting key."""
    union: dict[str, Any] = {}
    owner: dict[str, str] = {}
    problems: list[str] = []
    for sid, delta in deltas.items():
        for key, value in delta.items():
            if key in union and union[key] != value:
                problems.append(f"conflicting deltas: {owner[key]} sets {key} to {union[key]!r} and {sid} sets it "
                                f"to {value!r}; the winners cannot be bundled as they are")
                continue
            union.setdefault(key, value)
            owner.setdefault(key, sid)
    return union, problems


def integration_problems(store: Store, design: StudyDesign, *, revision: str | None, grader_version: str | None,
                         evaluator_version: str | None = None) -> list[str]:
    """Refusals for an integration design: integrated studies that are not promoted A/Bs on this revision
    and grader version, and a delta that is not exactly the union of theirs. Empty for other designs and
    for integrations registered before 2026-12-01 (no ``integrates``).

    Graders match as an A/A's do (``baseline.find_baseline``): the same grader version, or, in older
    stores without one, the same evaluator version."""
    if design.kind == "integration" and design.retrospective:
        from .retrospective import retrospective_problems  # promotion imports verdict; keep this module light
        return retrospective_problems(store, design, revision=revision)
    if design.kind != "integration" or not design.integrates:
        return []
    official = official_heads(store)
    problems: list[str] = []
    deltas: dict[str, dict[str, Any]] = {}
    for sid in design.integrates:
        found = official.get(sid)
        if found is None:
            problems.append(f"integrates {sid}: no official verdict is logged for it; only a promoted A/B can be "
                            "integrated")
            continue
        v = found[1]["verdict"]
        if v["kind"] != "ab" or v["decision"] != "promote":
            problems.append(f"integrates {sid}: its official verdict is {v['decision']} ({v['kind']}), not a "
                            "promoted A/B")
        if v.get("product_revision") != revision:
            problems.append(f"integrates {sid}: its verdict is on product revision {v.get('product_revision')}, "
                            f"not {revision}; rerun that A/B on this revision first")
        theirs = v.get("grader_version") or grader_version_of(store, v.get("evaluator_version"))
        same = ((grader_version is not None and theirs == grader_version)
                or (evaluator_version is not None and v.get("evaluator_version") == evaluator_version))
        if not same:
            problems.append(f"integrates {sid}: its verdict was graded by grader version {theirs or 'unknown'}, "
                            f"not {grader_version or 'unknown'}; rerun that A/B with these graders first")
        try:
            ab, _ = load_design(store, sid)
        except (OSError, KeyError, ValueError) as exc:
            problems.append(f"integrates {sid}: its design cannot be read ({exc})")
            continue
        deltas[sid] = dict(ab.delta)
    if len(deltas) < len(design.integrates):
        return problems
    union, conflicts = union_delta(deltas)
    problems += conflicts
    if not conflicts and union != dict(design.delta):
        missing = sorted(k for k in union if k not in design.delta)
        extra = sorted(k for k in design.delta if k not in union)
        changed = sorted(k for k in union if k in design.delta and union[k] != design.delta[k])
        parts = ([f"missing {missing}"] if missing else []) + ([f"not in any of them {extra}"] if extra else []) + (
            [f"different values for {changed}"] if changed else [])
        problems.append(f"the delta is not the union of the integrated studies' deltas: {'; '.join(parts)}")
    return problems
