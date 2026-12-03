"""Statistical power: how many matched pairs a comparison needs, from a logged A/A.

Every ``ab`` and ``integration`` design declares ``min_effect``, the smallest gain worth
finding. Before any spend ``improveloop.loop.run_study`` calls ``check_power``: it reads the
matching logged A/A (``baseline.find_baseline``), takes the per-pair difference spread from
it and computes the known pairs needed at ``ALPHA`` two-sided and ``POWER``, with a normal
approximation for paired differences::

    n = ((z_{1-alpha/2} + z_power) * s / d) ** 2

``s`` is the larger of two spreads:

- the A/A's measured standard deviation of per-pair differences, floored at ``sqrt(q)``,
  where ``q`` is an 80% one-sided upper confidence bound (Wilson) on the A/A's share of
  discordant pairs. A quiet A/A cannot make ``s`` near zero, and a small one plans with the
  spread it may really have (sizing from an upper confidence limit of a pilot's spread, as in
  Browne 1995, keeps the planned power more often than the point estimate does);
- the spread a true effect of ``d`` implies: a gain of ``d`` adds about ``d`` to the share of
  discordant pairs, so ``s ** 2 = (q + d) - d ** 2``. The verdict's interval is built from the
  A/B's own spread, which an effect widens; sizing from the A/A alone undercounts the pairs
  needed when the A/A has few discordant pairs.

This sizes the verdict's test that the interval's lower bound clears zero. The A/A is a
calibration gate, not a hurdle: it sets no band on the A/B mean, so the sizing has no band term.
The verdict also needs the mean to reach ``min_effect``; a true effect of exactly ``min_effect``
meets that about half the time, and a true effect of about ``d + z_power * s / sqrt(n)``
(``promoted_80``) is promoted with the planned power.

An ``integration`` with a ``harm_margin`` (``h``) is a no-harm check: it promotes when the interval's
lower bound is above ``-h``. It needs the pairs for that bound to clear ``-h`` with the planned power
when the true effect is ``min_effect`` (``d``, the diluted gain expected across the parent cohort,
0 or more), with the same spread ``s`` (taken at ``d``)::

    n = ((z_{1-alpha/2} + z_power) * s / (h + d)) ** 2

``aa_pairs_for_check`` sizes an A/A as a calibration check: the pairs that bring its interval
half-width to at most ``AA_HALF_WIDTH_SHARE`` of ``min_effect``.

A design with fewer expected known pairs than needed, or with no matching A/A, is refused.
Nothing turns this off. A design may only make it stricter (``confidence`` above
``1 - ALPHA``, ``power`` above ``POWER``). A ``pilot`` design is exempt: its verdict is capped
at preliminary.
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Sequence
from typing import Any

from pydantic import BaseModel, ConfigDict

from ..store import Store
from .baseline import find_baseline, registered_at
from .confirmation import borrowed_baseline
from .design import ALPHA, POWER, StudyDesign
from .evidence import load_runs, run_cost, scenario_key

COST_HEADROOM = 3.0  # suggested per-run max_cost_usd: this times the A/A's 95th percentile run cost
ASSUMED_SD = 0.5  # per-pair difference spread assumed only to size a first A/A, before any data
FLOOR_CONFIDENCE = 0.80  # one-sided upper bound on the A/A's discordance that floors the spread
# Target A/A interval half-width, as a share of min_effect. At half of min_effect, a harness bias as large
# as min_effect gives an A/A interval excluding zero about 97% of the time, and a bias of half of it about
# half the time.
AA_HALF_WIDTH_SHARE = 0.5
POWERED_KINDS = ("ab", "integration")


def z_values(alpha: float = ALPHA, power: float = POWER) -> tuple[float, float]:
    nd = statistics.NormalDist()
    return nd.inv_cdf(1 - alpha / 2), nd.inv_cdf(power)


def discordance_upper(discordant: int, pairs: int, confidence: float = FLOOR_CONFIDENCE) -> float:
    """A one-sided upper confidence bound (Wilson, ``FLOOR_CONFIDENCE``) on the share of discordant
    pairs. No pairs: 1, the most."""
    if pairs <= 0:
        return 1.0
    z, p = statistics.NormalDist().inv_cdf(confidence), discordant / pairs
    upper = (p + z * z / (2 * pairs) + z * math.sqrt(p * (1 - p) / pairs + z * z / (4 * pairs * pairs))) / (
        1 + z * z / pairs)
    return min(1.0, upper)


def sd_floor(discordant: int, pairs: int, confidence: float = FLOOR_CONFIDENCE) -> float:
    """The least per-pair spread an A/A can claim: the square root of ``discordance_upper``.
    Differences are -1, 0 or +1 with mean near zero, so their variance is about the discordance
    rate; planning with an upper bound keeps a small or quiet A/A from promising more power than
    it can give."""
    return math.sqrt(discordance_upper(discordant, pairs, confidence))


def effect_sd(q_upper: float, effect: float) -> float:
    """The per-pair spread under a true effect: discordance about ``q + d``, so ``s^2 = q + d - d^2``."""
    return math.sqrt(min(1.0, max(0.0, q_upper + effect - effect * effect)))


def pairs_needed(sd: float, min_effect: float, *, alpha: float = ALPHA, power: float = POWER) -> int | None:
    """Known pairs that put the interval's lower bound above zero with the given power when the true
    effect is ``min_effect``; None when ``min_effect <= 0``."""
    if min_effect <= 0:
        return None
    za, zp = z_values(alpha, power)
    return max(2, math.ceil(((za + zp) * sd / min_effect) ** 2 - 1e-9))


def integration_pairs_needed(sd: float, harm_margin: float, min_effect: float = 0.0, *, alpha: float = ALPHA,
                             power: float = POWER) -> int | None:
    """Known pairs that put the interval's lower bound above ``-harm_margin`` with the given power when the
    true effect is ``min_effect``; None when ``harm_margin + min_effect <= 0``."""
    return pairs_needed(sd, harm_margin + min_effect, alpha=alpha, power=power)


def detectable_effect(sd: float, pairs: int, *, alpha: float = ALPHA, power: float = POWER) -> float:
    """The smallest effect ``pairs`` known pairs detect with the given power."""
    za, zp = z_values(alpha, power)
    return (za + zp) * sd / math.sqrt(max(pairs, 1))


def promoted_80(sd: float, min_effect: float, pairs: int, power: float = POWER) -> float:
    """The true effect the full rule (lower bound above zero and mean at least ``min_effect``)
    promotes with ``power`` at ``pairs`` known pairs: ``min_effect + z_power * sd / sqrt(pairs)``.
    At a true effect of ``min_effect`` the mean condition holds about half the time."""
    return min_effect + z_values(power=power)[1] * sd / math.sqrt(max(pairs, 1))


def aa_pairs_for_check(sd: float, min_effect: float, *, alpha: float = ALPHA,
                       share: float = AA_HALF_WIDTH_SHARE) -> int | None:
    """A/A pairs whose interval half-width, ``z_{1-alpha/2} * sd / sqrt(n)``, is at most ``share`` of
    ``min_effect``. None when ``min_effect <= 0``."""
    if min_effect <= 0:
        return None
    za, _ = z_values(alpha)
    return max(2, math.ceil((za * sd / (share * min_effect)) ** 2 - 1e-9))


def aa_half_width(sd: float, pairs: int, alpha: float = ALPHA) -> float | None:
    """The interval half-width an A/A of ``pairs`` known pairs at spread ``sd`` gives (normal approximation)."""
    return z_values(alpha)[0] * sd / math.sqrt(pairs) if pairs > 0 else None


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Variance(_Model):
    """Per-pair difference spread, from a logged verdict (an A/A, or a pilot) or explicit numbers."""

    source: str | None
    pairs: int  # pairs in the denominator
    discordant: int  # pairs whose arms differ
    mean: float
    sd_measured: float
    sd_floor: float
    sd: float  # max(sd_measured, sd_floor): the A/A spread
    q_upper: float  # the upper bound on discordance behind sd_floor (and the effect spread)
    known_share: float  # pairs in the denominator / pairs that ran (pending excluded)


def variance(*, pairs: int, discordant: int, mean: float = 0.0, sd_measured: float | None = None,
             known_share: float = 1.0, source: str | None = None) -> Variance:
    if sd_measured is None:  # differences of -1, 0 or +1: their squares sum to the discordant count
        sd_measured = math.sqrt(max(0.0, (discordant - pairs * mean ** 2) / (pairs - 1))) if pairs > 1 else 0.0
    q = discordance_upper(discordant, pairs)
    floor = math.sqrt(q)
    return Variance(source=source, pairs=pairs, discordant=discordant, mean=mean, sd_measured=sd_measured,
                    sd_floor=floor, sd=max(sd_measured, floor), q_upper=q, known_share=known_share)


def sizing_sd(var: Variance, effect: float) -> float:
    """The spread the power check sizes with: the larger of the A/A spread and the effect spread."""
    return max(var.sd, effect_sd(var.q_upper, effect))


def required_pairs(var: Variance, effect: float, *, alpha: float = ALPHA, power: float = POWER) -> int | None:
    """Known pairs needed to detect ``effect`` against this A/A."""
    return pairs_needed(sizing_sd(var, effect), effect, alpha=alpha, power=power)


def required_integration_pairs(var: Variance, harm_margin: float, min_effect: float = 0.0, *,
                               alpha: float = ALPHA, power: float = POWER) -> int | None:
    """Known pairs a no-harm integration needs against this A/A: the bound ``-harm_margin`` cleared with
    the given power at a true effect of ``min_effect``, sized at the spread under that effect."""
    return integration_pairs_needed(sizing_sd(var, min_effect), harm_margin, min_effect, alpha=alpha, power=power)


def smallest_margin(var: Variance, pairs: int, min_effect: float = 0.0, *, alpha: float = ALPHA,
                    power: float = POWER) -> float:
    """The smallest harm margin ``pairs`` known pairs rule out with the given power at a true effect of
    ``min_effect``: ``(z_{1-alpha/2} + z_power) * s / sqrt(pairs) - min_effect``, at least 0."""
    return max(0.0, detectable_effect(sizing_sd(var, min_effect), pairs, alpha=alpha, power=power) - min_effect)


def design_required_pairs(var: Variance, design: StudyDesign) -> int | None:
    """Known pairs the power check needs for this design: the no-harm sizing for an integration with a
    harm margin, else the A/B sizing."""
    alpha = round(1 - design.confidence, 12)
    if design.no_harm:
        assert design.harm_margin is not None
        return required_integration_pairs(var, design.harm_margin, design.min_effect, alpha=alpha,
                                          power=design.power)
    return required_pairs(var, design.min_effect, alpha=alpha, power=design.power)


def smallest_detectable(var: Variance, pairs: int, *, alpha: float = ALPHA, power: float = POWER) -> float | None:
    """The smallest effect ``pairs`` known pairs detect against this A/A; None if not even 1.0."""
    def ok(d: float) -> bool:
        n = required_pairs(var, d, alpha=alpha, power=power)
        return n is not None and n <= pairs

    if not ok(1.0):
        return None
    lo, hi = 0.0, 1.0
    for _ in range(40):
        mid = (lo + hi) / 2
        lo, hi = (lo, mid) if ok(mid) else (mid, hi)
    return hi


def variance_of(v: dict[str, Any]) -> Variance:
    """Variance from a logged verdict (raw dict). Older verdicts without ``discordant`` are read from
    their pair counts, which only works for the ``known_pairs`` denominator."""
    counts = v["counts"]
    discordant, sd = v.get("discordant"), v.get("diff_sd")
    if discordant is None:
        if v.get("denominator") != "known_pairs":
            raise ValueError(f"verdict of {v['study_id']} has no discordant count; recompute it with this version")
        discordant = counts.get("recovered", 0) + counts.get("regressed", 0)
    # Pairs a setup rerun superseded are out of the evidence; their rerun pairs are counted instead.
    ran = sum(counts.values()) - counts.get("pending", 0) - counts.get("superseded", 0)
    return variance(pairs=v["n"], discordant=discordant, mean=v.get("mean_diff") or 0.0, sd_measured=sd,
                    known_share=(v["n"] / ran) if ran else 0.0, source=v["study_id"])


class CostStats(_Model):
    """Measured cost per run of a study's records. Unknown costs are counted, never zero."""

    study_id: str
    runs: int
    known: int
    unknown: int
    mean_usd: float | None
    p95_usd: float | None
    suggested_max_cost_usd: float | None  # COST_HEADROOM x p95


def run_costs(store: Store, study_id: str) -> CostStats:
    ids = list(dict.fromkeys(e.run_id for e in store.index(study_id)))
    records = load_runs(store, ids, purpose=f"power {study_id}")
    costs = sorted(c for r in records.values() if (c := run_cost(r)) is not None)
    p95 = costs[max(0, math.ceil(0.95 * len(costs)) - 1)] if costs else None
    return CostStats(study_id=study_id, runs=len(ids), known=len(costs), unknown=len(ids) - len(costs),
                     mean_usd=statistics.fmean(costs) if costs else None, p95_usd=p95,
                     suggested_max_cost_usd=None if p95 is None else round(COST_HEADROOM * p95, 6))


class PowerCheck(_Model):
    """The power check of one design, before any spend."""

    study_id: str
    kind: str
    min_effect: float
    alpha: float
    power: float
    planned_pairs: int
    harm_margin: float | None = None  # a no-harm integration: sized to rule out a loss larger than this
    baseline: str | None = None  # the A/A study id
    sd: float | None = None
    required_pairs: int | None = None
    expected_known_pairs: int | None = None
    cost_per_run_usd: float | None = None
    estimated_cost_usd: float | None = None  # runs needed for required_pairs x cost per run
    suggested_max_cost_usd: float | None = None
    problems: tuple[str, ...] = ()
    confirms: str | None = None  # a held-out confirmation: the A/A is borrowed from this integration

    def _source(self) -> str:
        return f"A/A {self.baseline}" + ("" if self.confirms is None else f", borrowed from {self.confirms}")

    def text(self) -> str:
        if self.kind not in POWERED_KINDS:
            return f"Power: not checked for a {self.kind} design."
        if self.required_pairs is None:
            return "Power: " + ("; ".join(self.problems) or "not computed")
        cost = "unknown" if self.estimated_cost_usd is None else f"about ${self.estimated_cost_usd:.2f}"
        if self.harm_margin is not None:
            return (f"Power (no-harm): ruling out a loss larger than harm_margin {self.harm_margin:g} at an expected "
                    f"gain of {self.min_effect:g} needs {self.required_pairs} known pairs ({self._source()}, sd "
                    f"{self.sd:.3f}); the design plans {self.planned_pairs}, about {self.expected_known_pairs} known. "
                    f"Cost at the required size: {cost}.")
        return (f"Power: min_effect {self.min_effect:g} needs {self.required_pairs} known pairs ({self._source()}, "
                f"sd {self.sd:.3f}); the design plans {self.planned_pairs}, about "
                f"{self.expected_known_pairs} known. Cost at the required size: {cost}.")


def alpha_of(design: StudyDesign) -> float:
    return round(1 - design.confidence, 12)


def planned_pairs(design: StudyDesign) -> int:
    return len(design.scenarios) * len(design.seeds) * design.replicates


def aa_size_hint(min_effect: float, alpha: float = ALPHA) -> int:
    """A/A pairs for a useful calibration check before any data: ``aa_pairs_for_check`` at ASSUMED_SD."""
    return aa_pairs_for_check(ASSUMED_SD, min_effect, alpha=alpha) or 0


def check_power(store: Store, design: StudyDesign, *, grader_version: str | None,
                evaluator_version: str | None) -> PowerCheck:
    """Refusal reasons for an underpowered design, with the numbers behind them.

    Only ``ab`` and ``integration`` designs are checked. The matching A/A is the one a verdict
    would use (``baseline.find_baseline``), counting only A/As logged before this design's
    registration.
    """
    alpha, n_planned = alpha_of(design), planned_pairs(design)
    base = dict(study_id=design.study_id, kind=design.kind, min_effect=design.min_effect, alpha=alpha,
                power=design.power, planned_pairs=n_planned, harm_margin=design.harm_margin)
    if design.kind not in POWERED_KINDS:
        return PowerCheck(**base)
    keys = [scenario_key(s) for s in design.scenarios]
    before = registered_at(store, design.study_id)
    problems: list[str] = []
    if design.confirms is not None:  # a held-out confirmation borrows the confirmed integration's A/A
        borrowed = borrowed_baseline(store, design, revision=design.parent_revision, grader_version=grader_version,
                                     evaluator_version=evaluator_version, before=before)
        problems += borrowed.problems
        aa = borrowed.aa
        base["confirms"] = design.confirms
        if aa is None:
            return PowerCheck(**base, problems=tuple(problems))
    else:
        found = find_baseline(store, revision=design.parent_revision, check=design.primary.check, scenarios=keys,
                              evaluator_version=evaluator_version, grader_version=grader_version, before=before)
        if found.blocking:
            problems.append(f"A/A {', '.join(found.blocking)} has an interval excluding zero on these scenarios; "
                            "fix setup or grading before an A/B")
        aa = found.aa
    if aa is None:
        # The effect scale the study must resolve: min_effect, or harm_margin + min_effect for a no-harm check.
        scale = design.min_effect + (design.harm_margin or 0.0) if design.no_harm else design.min_effect
        margin_flag = f" --harm-margin {design.harm_margin:g}" if design.no_harm else ""
        problems.append(
            f"no matching A/A: first run a `kind: aa` design on product revision {design.parent_revision}, with the "
            f"same graders and primary check {design.primary.check}, over these {len(keys)} scenarios or a superset. "
            f"Then `improveloop power --study AA_STUDY --min-effect {design.min_effect:g}{margin_flag}` gives the "
            f"pairs needed and their cost (unknown until the A/A has run). If the per-pair sd is near {ASSUMED_SD}, an "
            f"A/A of about {aa_size_hint(scale, alpha)} pairs keeps its interval half-width near {scale:g} / 2, "
            "so it can catch a harness bias that large")
        return PowerCheck(**base, problems=tuple(problems))
    var = variance_of(aa)
    sd = sizing_sd(var, design.min_effect)
    required = design_required_pairs(var, design)
    costs = run_costs(store, aa["study_id"])
    expected = math.floor(n_planned * var.known_share + 1e-9)
    estimated = None
    if required is not None and costs.mean_usd is not None and var.known_share > 0:
        estimated = round(2 * math.ceil(required / var.known_share) * costs.mean_usd, 4)
    info = dict(baseline=aa["study_id"], sd=sd, required_pairs=required,
                expected_known_pairs=expected, cost_per_run_usd=costs.mean_usd, estimated_cost_usd=estimated,
                suggested_max_cost_usd=costs.suggested_max_cost_usd)
    where = (f"alpha {alpha:g} two-sided, power {design.power:g}, per-pair sd {sd:.3f} under the effect, from A/A "
             f"{aa['study_id']} ({var.discordant}/{var.pairs} pairs discordant)")
    target = (f"ruling out a loss larger than harm_margin {design.harm_margin:g} at an expected gain of "
              f"{design.min_effect:g}" if design.no_harm else f"min_effect {design.min_effect:g}")
    if required is None:
        problems.append("no min_effect declared; power cannot be checked")
    elif expected < required:
        per = len(design.scenarios) * design.replicates
        seeds = math.ceil(required / max(var.known_share, 1e-9) / per)
        cost = "unknown" if estimated is None else f"about ${estimated:.2f} ({costs.mean_usd:.4f} USD per run measured)"
        problems.append(
            f"underpowered: {target} needs {required} known pairs ({where}); the design plans "
            f"{n_planned} pairs, about {expected} known. Plan at least {math.ceil(required / max(var.known_share, 1e-9))} "
            f"pairs, for example {seeds} seeds on these {len(design.scenarios)} scenarios. Estimated cost: {cost}"
            + ("" if costs.suggested_max_cost_usd is None else
               f"; suggested limits.max_cost_usd {costs.suggested_max_cost_usd:g}"))
    return PowerCheck(**base, **info, problems=tuple(problems))


def explicit_variance(*, pass_rate: float | None = None, discordance: float | None = None,
                      sd: float | None = None, aa_pairs: int | None = None) -> Variance:
    """Variance from explicit numbers: an sd, else a discordance rate, else a baseline pass rate
    (arms independent, discordance 2p(1-p)). With ``aa_pairs``, the discordance floor applies."""
    if sd is None and discordance is None:
        if pass_rate is None:
            raise ValueError("give sd, discordance or a baseline pass rate")
        discordance = 2 * pass_rate * (1 - pass_rate)
    if aa_pairs:
        k = round((discordance if discordance is not None else (sd or 0.0) ** 2) * aa_pairs)
        return variance(pairs=aa_pairs, discordant=k, sd_measured=sd if sd is not None else math.sqrt(discordance or 0),
                        source="explicit")
    s = sd if sd is not None else math.sqrt(discordance or 0.0)
    return Variance(source="explicit", pairs=0, discordant=0, mean=0.0, sd_measured=s, sd_floor=0.0, sd=s,
                    q_upper=discordance if discordance is not None else s * s, known_share=1.0)


class PowerRow(_Model):
    min_effect: float
    sd: float  # the sizing spread for this effect
    required_pairs: int | None
    runs: int | None
    estimated_cost_usd: float | None
    promoted_80: float | None  # true effect the full rule promotes with the planned power at required_pairs
    aa_pairs_for_check: int | None  # A/A pairs for a half-width of at most AA_HALF_WIDTH_SHARE * min_effect
    aa_cost_usd: float | None  # cost of those A/A pairs


class IntegrationRow(_Model):
    """No-harm sizing for one harm margin and expected (diluted) gain."""

    harm_margin: float
    min_effect: float
    sd: float
    required_pairs: int | None
    runs: int | None
    estimated_cost_usd: float | None


class PowerReport(_Model):
    variance: Variance
    alpha: float
    power: float
    rows: tuple[PowerRow, ...]
    detectable: dict[str, float | None]  # pairs -> smallest detectable effect (None: not even 1.0)
    costs: CostStats | None = None
    cost_per_run_usd: float | None = None
    aa_half_width_share: float = AA_HALF_WIDTH_SHARE
    aa_half_width: float | None = None  # this A/A's own interval half-width (normal approximation)
    integration: tuple[IntegrationRow, ...] = ()  # no-harm sizing, when harm margins were given
    smallest_margin: dict[str, float] = {}  # pairs -> smallest harm margin ruled out at the first expected gain

    def text(self) -> str:
        v = self.variance
        lines = [f"A/A per-pair sd {v.sd:.3f} (measured {v.sd_measured:.3f}, discordance floor {v.sd_floor:.3f}; "
                 f"{v.discordant}/{v.pairs} pairs discordant, upper bound {v.q_upper:.3f}) from {v.source}; "
                 f"alpha {self.alpha:g} two-sided, power {self.power:g}. Pairs for the interval's lower bound to "
                 "clear zero when the true effect is min_effect, sized with the larger of that sd and the spread "
                 "under the effect, sqrt(q + d - d^2)."]
        def usd(x: float | None) -> str:
            return "cost unknown" if x is None else f"about ${x:.2f}"

        for r in self.rows:
            if r.required_pairs is None:
                lines.append(f"  min_effect {r.min_effect:g}: not computed (min_effect must be above 0)")
                continue
            lines.append(f"  min_effect {r.min_effect:g} (sd {r.sd:.3f}): {r.required_pairs} known pairs, {r.runs} runs, "
                         f"{usd(r.estimated_cost_usd)}; the mean must also reach {r.min_effect:g}, so a true effect "
                         f"of {r.min_effect:g} is promoted about half the time and one of {r.promoted_80:.3f} "
                         f"{self.power:.0%} of the time")
        for pairs, d in self.detectable.items():
            lines.append(f"  {pairs} known pairs detect an effect of {d:.3f} or more" if d is not None
                         else f"  {pairs} known pairs detect no effect up to 1.0")
        share = self.aa_half_width_share
        own = "" if self.aa_half_width is None else f" This A/A's half-width is about {self.aa_half_width:.3f}."
        lines.append(f"A/A as a calibration check (target half-width at most {share:g} x min_effect, at sd "
                     f"{v.sd:.3f}):{own}")
        for r in self.rows:
            if r.aa_pairs_for_check is not None:
                lines.append(f"  min_effect {r.min_effect:g}: half-width {share * r.min_effect:.3f} needs about "
                             f"{r.aa_pairs_for_check} A/A pairs, {usd(r.aa_cost_usd)}")
        if self.integration:
            lines.append("Integration (no-harm check: promote when the interval's lower bound is above -harm_margin), "
                         "sized at the spread under the expected gain:")
            for ir in self.integration:
                lines.append(f"  harm_margin {ir.harm_margin:g}, expected gain {ir.min_effect:g} (sd {ir.sd:.3f}): "
                             + (f"{ir.required_pairs} known pairs, {ir.runs} runs, {usd(ir.estimated_cost_usd)}"
                                if ir.required_pairs is not None else "not computed"))
            for pairs, h in self.smallest_margin.items():
                lines.append(f"  {pairs} known pairs rule out a loss larger than {h:.3f}")
        if self.costs is not None:
            c = self.costs
            if c.mean_usd is None or c.p95_usd is None:
                lines.append(f"Measured cost per run: unknown ({c.unknown} runs with unknown cost).")
            else:
                lines.append(f"Measured cost per run: mean {c.mean_usd:.4f}, 95th percentile {c.p95_usd:.4f} USD "
                             f"({c.known} known, {c.unknown} unknown). Suggested limits.max_cost_usd: "
                             f"{c.suggested_max_cost_usd:.4f} ({COST_HEADROOM:g} x the 95th percentile).")
        return "\n".join(lines)


def power_report(var: Variance, *, min_effects: Sequence[float], pairs: Sequence[int] = (), alpha: float = ALPHA,
                 power: float = POWER, costs: CostStats | None = None,
                 cost_per_run_usd: float | None = None, harm_margins: Sequence[float] = ()) -> PowerReport:
    """Sizing for each ``min_effect``; with ``harm_margins``, also the no-harm integration sizing for each
    margin and expected gain (``min_effects`` then read as the diluted gains, 0 allowed)."""
    per_run = cost_per_run_usd if cost_per_run_usd is not None else (costs.mean_usd if costs else None)
    share = var.known_share or 1.0
    rows = []
    def cost(n: int | None) -> tuple[int | None, float | None]:
        runs = None if n is None else 2 * math.ceil(n / share)
        return runs, None if runs is None or per_run is None else round(runs * per_run, 4)

    for d in min_effects:
        n = required_pairs(var, d, alpha=alpha, power=power)
        runs, usd = cost(n)
        sd = sizing_sd(var, d)
        check = aa_pairs_for_check(var.sd, d, alpha=alpha)
        rows.append(PowerRow(min_effect=d, sd=sd, required_pairs=n, runs=runs, estimated_cost_usd=usd,
                             promoted_80=None if n is None else round(promoted_80(sd, d, n, power), 4),
                             aa_pairs_for_check=check, aa_cost_usd=cost(check)[1]))
    detectable = {str(n): None if (d := smallest_detectable(var, n, alpha=alpha, power=power)) is None
                  else round(d, 4) for n in pairs}
    integration = []
    for h in harm_margins:
        for d in min_effects:
            n = required_integration_pairs(var, h, d, alpha=alpha, power=power)
            runs, usd = cost(n)
            integration.append(IntegrationRow(harm_margin=h, min_effect=d, sd=sizing_sd(var, d), required_pairs=n,
                                              runs=runs, estimated_cost_usd=usd))
    margins = ({str(n): round(smallest_margin(var, n, min_effects[0] if min_effects else 0.0, alpha=alpha,
                                              power=power), 4) for n in pairs} if harm_margins else {})
    return PowerReport(variance=var, alpha=alpha, power=power, rows=tuple(r for r in rows if r.min_effect > 0 or
                                                                          not harm_margins),
                       detectable=detectable, costs=costs, cost_per_run_usd=per_run,
                       aa_half_width=aa_half_width(var.sd, var.pairs, alpha), integration=tuple(integration),
                       smallest_margin=margins)
