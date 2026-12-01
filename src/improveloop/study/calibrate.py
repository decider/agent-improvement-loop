"""Calibrate the decision rule on recorded A/A pairs, for free.

``calibrate`` resamples an A/A's pairs with replacement, injects a synthetic effect of a chosen
size into the treatment arm and replays the real decision rule (``verdict.decide``) many times
with a fixed seed. It reports how often the rule promotes:

- at zero effect, the false-promote rate (it should stay near 5% or below);
- at each effect size and number of pairs, the detection rate. The power check sizes for the
  interval's lower bound clearing zero at a true effect of ``min_effect``; the rule also needs the
  mean to reach ``min_effect``, so at exactly ``min_effect`` the rule promotes about half the time
  and reaches the planned power near ``power.promoted_80``. ``lower_above_zero`` reports the
  first test alone.

Each resampled pair's arms are swapped at random (an A/A's arms are exchangeable), so zero
effect is centred at zero rather than at the A/A's chance mean. The effect is injected by
turning failed treatment outcomes into passes with the probability that raises the treatment
pass rate by exactly the effect on average. Each replay's interval is
a percentile bootstrap of the mean difference with the same resampling distribution as
``verdict.bootstrap_ci`` (differences of -1, 0 or +1, so it draws the resampled counts directly),
so the numbers match the rule in distribution, not bit for bit. Guardrails are taken as passing
and the floor as met, so the rates measure the statistical test alone. No model call, no spend.

With ``harm_margin`` it replays the no-harm integration rule instead (promote when the interval's
lower bound is above ``-harm_margin``). A negative effect turns passing treatment outcomes into
failures. The false-pass rate is the promote rate at a true effect of ``-harm_margin`` or lower (it
should stay near alpha / 2, 2.5%); at a true effect of ``min_effect`` (the diluted gain expected) and
the pairs the check asks for, the promote rate should reach the planned power.
"""

from __future__ import annotations

import random
from collections.abc import Sequence

from pydantic import BaseModel, ConfigDict

from ..store import Store
from .design import POWER, load_design
from .power import required_integration_pairs, required_pairs, sizing_sd, variance
from .verdict import decide, paired_outcomes

DEFAULT_EFFECTS = (0.0, 0.05, 0.10, 0.15, 0.20)
DEFAULT_REPLAYS = 400
DEFAULT_BOOTSTRAP = 1000


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Cell(_Model):
    effect: float
    pairs: int
    replays: int
    promote: int
    reject: int
    no_effect: int
    promote_rate: float
    lower_above_zero_rate: float = 0.0  # replays whose interval's lower bound is above zero


class Calibration(_Model):
    source: str | None
    aa_pairs: int
    discordant: int
    treatment_pass_rate: float
    min_effect: float
    confidence: float
    power: float
    sd: float
    required_pairs: dict[str, int | None]  # effect -> known pairs the power check asks for
    seed: int
    bootstrap_samples: int
    cells: tuple[Cell, ...]
    harm_margin: float | None = None  # set: the no-harm integration rule was replayed
    integration_pairs: int | None = None  # known pairs the no-harm power check asks for at min_effect

    @property
    def false_promote_rate(self) -> float | None:
        """A/B rule: the promote rate at zero effect. No-harm rule: the highest promote rate at a true
        effect of -harm_margin or lower (a false pass)."""
        if self.harm_margin is not None:
            harmful = [c.promote_rate for c in self.cells if c.effect <= -self.harm_margin + 1e-12]
            return max(harmful) if harmful else None
        zero = [c.promote_rate for c in self.cells if c.effect == 0]
        return max(zero) if zero else None

    def text(self) -> str:
        lines = [f"Calibration on {self.source}: {self.aa_pairs} A/A pairs, {self.discordant} discordant, treatment "
                 f"pass rate {self.treatment_pass_rate:.2f}, sizing sd at min_effect {self.sd:.3f}.",
                 f"Rule: confidence {self.confidence:g}, min_effect {self.min_effect:g}; seed {self.seed}, "
                 f"{self.cells[0].replays if self.cells else 0} replays per cell, {self.bootstrap_samples} bootstrap "
                 "samples each.",
                 (f"False-promote rate at zero effect: {self.false_promote_rate}" if self.harm_margin is None else
                  f"No-harm rule, harm_margin {self.harm_margin:g}: the check asks for {self.integration_pairs} known "
                  f"pairs at an expected gain of {self.min_effect:g}. False-pass rate at a true effect of "
                  f"-{self.harm_margin:g} or lower: {self.false_promote_rate}"),
                 "Promote rate by effect (rows) and known pairs (columns):"]
        pairs = sorted({c.pairs for c in self.cells})
        lines.append("  effect  needs | " + " ".join(f"{n:>6}" for n in pairs))
        for effect in sorted({c.effect for c in self.cells}):
            row = {c.pairs: c.promote_rate for c in self.cells if c.effect == effect}
            need = self.required_pairs.get(f"{effect:g}")
            lines.append(f"  {effect:6.3f} {('-' if need is None else need):>6} | "
                         + " ".join(f"{row[n]:6.3f}" if n in row else "     -" for n in pairs))
        lines.append("Share with the interval's lower bound above zero (the test the power check sizes):")
        for effect in sorted({c.effect for c in self.cells}):
            row = {c.pairs: c.lower_above_zero_rate for c in self.cells if c.effect == effect}
            lines.append(f"  {effect:6.3f}        | " + " ".join(f"{row[n]:6.3f}" if n in row else "     -"
                                                            for n in pairs))
        return "\n".join(lines)


def _interval(n: int, up: int, down: int, *, samples: int, confidence: float,
              rng: random.Random) -> tuple[float, float]:
    """Percentile bootstrap interval of the mean of n differences (up of +1, down of -1, rest 0)."""
    means = []
    for _ in range(samples):
        u = rng.binomialvariate(n, up / n) if up else 0
        rest = n - u
        d = rng.binomialvariate(rest, down / (n - up)) if down and rest else 0
        means.append((u - d) / n)
    means.sort()
    tail = (1 - confidence) / 2
    return means[int(tail * (samples - 1))], means[int((1 - tail) * (samples - 1))]


def calibrate(pairs: Sequence[tuple[bool, bool]], *, effects: Sequence[float] = DEFAULT_EFFECTS,
              pair_counts: Sequence[int] | None = None, min_effect: float = 0.1,
              confidence: float = 0.95, power: float = POWER, replays: int = DEFAULT_REPLAYS,
              bootstrap_samples: int = DEFAULT_BOOTSTRAP, seed: int = 0, source: str | None = None,
              harm_margin: float | None = None) -> Calibration:
    """Replay the decision rule on resampled A/A pairs with injected effects. Deterministic for a seed.
    With ``harm_margin``, replay the no-harm integration rule."""
    if not pairs:
        raise ValueError("no A/A pairs to resample")
    n_aa = len(pairs)
    discordant = sum(1 for c, t in pairs if c != t)
    mean_aa = sum(float(t) - float(c) for c, t in pairs) / n_aa
    var = variance(pairs=n_aa, discordant=discordant, mean=mean_aa, source=source)
    t_fail = sum((not c) + (not t) for c, t in pairs) / (2 * n_aa)  # either arm, as arms are swapped
    alpha = round(1 - confidence, 12)
    kind = "ab" if harm_margin is None else "integration"
    integ = (None if harm_margin is None else
             required_integration_pairs(var, harm_margin, min_effect, alpha=alpha, power=power))
    need = ({} if harm_margin is not None else
            {f"{d:g}": required_pairs(var, d, alpha=alpha, power=power) if d > 0 else None for d in effects})
    if pair_counts is None:
        base = (integ if harm_margin is not None else required_pairs(var, min_effect, alpha=alpha, power=power)) or n_aa
        pair_counts = sorted({n_aa, max(2, base // 2), base, base * 2})
    cells = []
    for effect in effects:
        if effect > t_fail:
            raise ValueError(f"effect {effect:g} is larger than the A/A's treatment failure rate {t_fail:.3f}")
        if -effect > 1 - t_fail:
            raise ValueError(f"effect {effect:g} is larger in size than the A/A's pass rate {1 - t_fail:.3f}")
        flip = effect / t_fail if t_fail and effect > 0 else 0.0
        drop = -effect / (1 - t_fail) if effect < 0 else 0.0  # a loss: passing treatments turned into failures
        for n in pair_counts:
            rng = random.Random(f"{seed}:{effect:g}:{n}")
            tally = {"promote": 0, "reject": 0, "no_effect": 0}
            lower = 0
            for _ in range(replays):
                up = down = 0
                for _ in range(n):
                    c, t = pairs[rng.randrange(n_aa)]
                    if rng.random() < 0.5:  # an A/A's arms are exchangeable: swapping centres zero effect at 0
                        c, t = t, c
                    if not t and rng.random() < flip:  # (draws as before, so A/B replays are unchanged)
                        t = True
                    elif t and drop and rng.random() < drop:
                        t = False
                    up += t and not c
                    down += c and not t
                ci = _interval(n, up, down, samples=bootstrap_samples, confidence=confidence, rng=rng)
                lower += ci[0] > 0
                decision, _ = decide(kind=kind, problems=[], n=n, floor=1, mean=(up - down) / n, ci=ci,
                                     min_effect=min_effect, guardrails=[], harm_margin=harm_margin)
                if decision in tally:
                    tally[decision] += 1
            cells.append(Cell(effect=effect, pairs=n, replays=replays, promote_rate=tally["promote"] / replays,
                              lower_above_zero_rate=lower / replays, **tally))
    return Calibration(source=source, aa_pairs=n_aa, discordant=discordant, treatment_pass_rate=1 - t_fail,
                       min_effect=min_effect, confidence=confidence, power=power,
                       sd=sizing_sd(var, min_effect),
                       required_pairs=need, seed=seed, bootstrap_samples=bootstrap_samples, cells=tuple(cells),
                       harm_margin=harm_margin, integration_pairs=integ)


def calibrate_study(store: Store, study_id: str, *, min_effect: float = 0.1, **kw: object) -> Calibration:
    """Calibrate on a stored A/A."""
    design, _ = load_design(store, study_id)
    if design.kind != "aa":
        raise ValueError(f"{study_id} is a {design.kind} study; calibrate on an A/A")
    return calibrate(paired_outcomes(store, study_id), min_effect=min_effect,
                     confidence=design.confidence, source=study_id, **kw)  # type: ignore[arg-type]
