"""Held-out confirmation of a promoted integration (since 2026-12-03).

After an integration promotes, the frozen candidate runs once on reserved held-out scenarios. The
design is an integration with ``confirms: <integration study id>``. It cannot have an A/A of its
own: an A/A on the held-out scenarios would be their first exposure, and the confirmation's runs
would then be development evidence. So it borrows the harness calibration of the integration it
confirms: the A/A named in that verdict's ``power_baseline`` gates it and sizes it. The A/A
calibrates the harness (setup, grading, run-to-run spread), which the held-out cases share.

``confirmation_problems`` refuses, before any spend and again at verdict time, a confirmation that:

- runs a scenario whose split is not ``heldout``, or one whose first exposure was not this study's run;
- names a study that is not an integration whose official verdict decided ``promote`` on the same
  product revision and grader version (or that is itself a confirmation);
- differs from that integration's registered design in ``integrates``, ``levers``, ``delta``,
  ``base_config`` or primary check.

It uses the integration rule ``no-harm-v1`` with its own ``harm_margin`` and ``min_effect``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..store import Store
from . import heldout
from .baseline import find_baseline, grader_version_of, official_heads
from .design import StudyDesign, load_design
from .evidence import scenario_key


def _same_graders(store: Store, v: dict[str, Any], grader_version: str | None, evaluator_version: str | None) -> bool:
    theirs = v.get("grader_version") or grader_version_of(store, v.get("evaluator_version"))
    return ((grader_version is not None and theirs == grader_version)
            or (evaluator_version is not None and v.get("evaluator_version") == evaluator_version))


def confirmed_verdict(store: Store, design: StudyDesign, *, before: int | None = None) -> dict[str, Any] | None:
    """The official verdict of the integration this design confirms, as it stood before ``before``."""
    if design.confirms is None:
        return None
    head = official_heads(store, before=before).get(design.confirms)
    return None if head is None else head[1]["verdict"]


def confirmation_problems(store: Store, design: StudyDesign, *, revision: str | None, grader_version: str | None,
                          evaluator_version: str | None = None, before: int | None = None) -> list[str]:
    """Plain reasons a held-out confirmation cannot be run or decided. Empty for other designs.

    ``before`` is the confirmation's registration position (None before it is registered): only
    verdicts logged before it count."""
    if design.confirms is None:
        return []
    problems: list[str] = []
    dev = [scenario_key(s) for s in design.scenarios if s.split != "heldout"]
    if dev:
        problems.append(f"a held-out confirmation runs held-out scenarios only; {', '.join(dev)} "
                        "are not split heldout")
    mine = {r.run_id for r, _ in design.planned()} | {e.run_id for e in store.index(design.study_id)}
    exposed = [scenario_key(s) for s in design.scenarios
               if s.split == "heldout" and not heldout.first_run_by(store, s, mine)]
    if exposed:
        problems.append(f"held-out scenarios {', '.join(exposed)} were already exposed (read or run) before this "
                        "confirmation ran them; they are development evidence now, so use unexposed held-out cases")
    cid = design.confirms
    v = confirmed_verdict(store, design, before=before)
    if v is None:
        problems.append(f"confirms {cid}: no official verdict is logged for it; only a promoted integration can be "
                        "confirmed")
        return problems
    if v["kind"] != "integration" or v["decision"] != "promote" or v.get("confirms"):
        what = "a held-out confirmation" if v.get("confirms") else f"{v['decision']} ({v['kind']})"
        problems.append(f"confirms {cid}: its official verdict is {what}, not a promoted integration")
    if v.get("product_revision") != revision:
        problems.append(f"confirms {cid}: its verdict is on product revision {v.get('product_revision')}, not "
                        f"{revision}; a confirmation runs the revision that was integrated")
    if not _same_graders(store, v, grader_version, evaluator_version):
        theirs = v.get("grader_version") or grader_version_of(store, v.get("evaluator_version"))
        problems.append(f"confirms {cid}: its verdict was graded by grader version {theirs or 'unknown'}, not "
                        f"{grader_version or 'unknown'}")
    if v.get("power_baseline") is None:
        problems.append(f"confirms {cid}: its verdict names no backing A/A (power_baseline) to borrow")
    try:
        theirs_design, _ = load_design(store, cid)
    except (OSError, KeyError, ValueError) as exc:
        problems.append(f"confirms {cid}: its design cannot be read ({exc})")
        return problems
    same = {
        "integrates": set(design.integrates) == set(theirs_design.integrates),
        "levers": set(design.lever_ids) == set(theirs_design.lever_ids),
        "delta": dict(design.delta) == dict(theirs_design.delta),
        "base_config": dict(design.base_config) == dict(theirs_design.base_config),
        "primary check": design.primary.check == theirs_design.primary.check,
    }
    differ = [name for name, ok in same.items() if not ok]
    if differ:
        problems.append(f"confirms {cid}: the frozen candidate must match its registered design, but "
                        f"{', '.join(differ)} differ")
    return problems


@dataclass(frozen=True)
class Borrowed:
    """The A/A a confirmation borrows from the integration it confirms."""

    aa: dict[str, Any] | None = None  # the borrowed A/A's official verdict
    blocking: list[str] = field(default_factory=list)  # A/As on the integration's scenarios whose interval excludes zero
    problems: list[str] = field(default_factory=list)  # why no A/A could be borrowed


def borrowed_baseline(store: Store, design: StudyDesign, *, revision: str | None, grader_version: str | None,
                      evaluator_version: str | None, before: int | None) -> Borrowed:
    """The confirmed integration's backing A/A (its verdict's ``power_baseline``), read as an A/A would be
    for that integration's scenarios on ``revision`` with these graders, as logged before ``before``.
    Any A/A on those scenarios whose interval excludes zero blocks the confirmation."""
    v = confirmed_verdict(store, design, before=before)
    aa_id = None if v is None else v.get("power_baseline")
    if v is None or aa_id is None:
        return Borrowed(problems=[f"no A/A to borrow: the confirmed integration {design.confirms} has no official "
                                  "verdict naming a backing A/A"])
    found = find_baseline(store, revision=revision, check=design.primary.check, scenarios=v["scenarios"],
                          evaluator_version=evaluator_version, grader_version=grader_version, before=before)
    aa = next((a for a in found.covering if a["study_id"] == aa_id), None)
    problems = [] if aa is not None else [
        f"no A/A to borrow: {aa_id}, the A/A behind {design.confirms}, is not an official A/A over its scenarios on "
        f"product revision {revision}, primary check {design.primary.check} and these graders"]
    if found.blocking:
        problems.append(f"borrowed calibration blocked: A/A {', '.join(found.blocking)} has an interval excluding zero "
                        f"on the scenarios of {design.confirms}; fix setup or grading first")
    return Borrowed(aa=aa, blocking=list(found.blocking), problems=problems)
