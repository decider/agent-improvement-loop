# Airline desk studies

Study designs for the multi-agent airline desk (`products/airline_desk`). Each design compares the seeded weak triage prompt with one change, from the same starting states.

| Design | Kind | Change | Expected decision |
|---|---|---|---|
| `1-aa-weak.yaml` | A/A | none (weak prompt against itself) | `no_effect`; the calibration gate for the A/Bs |
| `2-ab-fix.yaml` | A/B | `prompts.triage`: weak → `triage_seeded_fixed.md` | `promote` |
| `3-ab-placebo.yaml` | A/B | `prompts.triage`: weak → `triage_seeded_placebo.md` | `no_effect` (or `reject`) |

Templates say `parent_revision: CURRENT`. Fill in the desk's current revision with `python -m airline_desk.designs TEMPLATE... --out DIR`, then run the filled designs, A/A first.

## Free designs (this folder)

Scripted desk and scripted customer on 12 tasks, 2 seeds: 48 runs per design, no model call, no key. `make demo` runs all three; see the root README.

**A demonstration of the mechanics, not evidence.** The scripted arms are deterministic, so the second seed repeats the first seed's outcomes exactly. The extra seed exists only so the A/Bs meet the power check: the A/A has no discordant pair, so sizing uses the spread a true effect implies, and `min_effect: 0.3` (just below the fix's +0.33, 4 of 12 tasks) needs 21 known pairs of the 24 planned. Real models need real repeats; see the paid designs below.

## Paid designs (`paid/`): the real acceptance test

These designs ran on 29 November 2026; results and cost are in `docs/acceptance.md`. They use a structural seed, because a real model shrugged off the prompt seed above (see that file).

| Design | Kind | Change | Result |
|---|---|---|---|
| `paid/1-aa.yaml` | A/A | none (broken roster against itself) | `no_effect`, 45 of 47 pairs unchanged |
| `paid/2-fix.yaml` | A/B | `handoffs`: `handoffs_seeded_broken.yaml` → `handoffs.yaml` | `promote`, +0.19 mean paired difference, 10 recovered, 1 regressed |
| `paid/3-placebo.yaml` | A/B | `handoffs`: broken → `handoffs_seeded_placebo.yaml` | `no_effect` |

The seeded roster drops `update_reservation_flights` and `cancel_reservation` from every agent; the placebo rewords and reorders it with the same tools missing. Tasks: 12 dev tasks that need those tools plus 4 that do not, 3 seeds, so 48 pairs per design against a floor of 30. None has facts for tau2's model judge. The desk runs on `openai/gpt-4.1-mini`; the customer is tau2's user simulator on the pinned `openai/gpt-4.1-2025-04-14`. Any agent model works here because no model judge is involved; with judged tasks, pick an agent from another family than the judge (the product refuses otherwise).

```sh
export OPENAI_API_KEY=...      # the desk and the user simulator
for d in 1-aa 2-fix 3-placebo; do
  .venv/bin/improveloop study run examples/airline_desk/paid/$d.yaml --project airline_desk.project \
    --root runs/paid --campaign desk-paid --max-usd 80 --workers 6
done
.venv/bin/improveloop review --study acc-roster-fix --root runs/paid --out runs/paid/review
```

Measured: about $0.047 per run, so about $4.5 per 96-run design; each design reserves its worst case ($0.40 per run, $38.40) before it starts, so give the campaign room for one design at a time plus what is already spent. Set `--max-usd`, not `--max-calls`: the desk can make several model calls in one step (one per handoff).
