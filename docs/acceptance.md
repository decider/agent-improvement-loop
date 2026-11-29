# Acceptance test with real models

**Result:** with real models, the loop kept the real fix and rejected the placebo, after an A/A noise check, on the multi-agent airline desk. Run on 29 November 2026; total known model spend for all paid work was 23.78 USD, with no unknown costs.

## Final studies

The desk ran on `openai/gpt-4.1-mini`; tau2-bench's user simulator ran on `openai/gpt-4.1-2025-04-14`. Each study: 16 airline dev tasks (12 that need flight changes or cancellations, 4 that do not), 3 seeds, 48 matched pairs, sample floor 30, guardrails on cost per pair and the database check. Designs: `examples/airline_desk/paid/`.

| Study | Change | Decision | Pairs | Mean paired difference (95% interval) | Pass rate control → treatment | Cost |
|---|---|---|---|---|---|---|
| A/A | none | no_effect | 1 recovered, 1 regressed, 45 unchanged, 1 censored | 0.00 (−0.06, +0.06) | 10/47 → 10/47 | 4.95 USD |
| Real fix | broken roster → correct roster | **promote** | 10 recovered, 1 regressed, 36 unchanged, 1 censored | +0.19 (+0.06, +0.32) | 10/47 → 19/48 | 4.15 USD |
| Placebo | broken roster → reworded roster | no_effect | 2 recovered, 0 regressed, 46 unchanged | +0.04 (0.00, +0.10) | 9/48 → 11/48 | 4.51 USD |

## What went wrong on the way, and what changed

1. **A real model ignored the prompt seed.** The first paid set used the scripted demo's seed: a triage prompt that routes cancellations to the wrong specialist. With gpt-4.1-mini the triage agent mostly routed to the right specialist anyway, so the "fix" had nothing to fix: A/A, fix and placebo were all `no_effect` (fix: 1 recovered, 4 regressed). The loop was right not to promote it.
2. **A misleading tool description did not bite either.** A pilot told the agents that `get_reservation_details` was deprecated. The override reached the model, but it kept calling the tool, apparently because the domain policy tells it to. Broken arm 4/6, fixed arm 4/6.
3. **A structural seed bites.** A roster that drops the change and cancel tools from every agent: broken arm 0/6, fixed arm 2/6 in a pilot. The final studies use it.
4. **The engine rejected a real fix for the wrong reason.** The first run of the real fix measured +0.20 (+0.07, +0.35) with a cheaper treatment, but was rejected for `guardrail_failed:cost_per_pair`: the cost guardrail defaulted to higher-is-better, so lower cost counted as a regression. Fix: `cost_per_pair` now defaults to lower-is-better, and `run_study` refuses a design whose cost guardrail points the other way. The registered design could not be edited, so the fix ran again as a new study on fresh seeds (the "Real fix" row above).
5. **The budget guard worked.** The fix and placebo studies were first refused before any spend because their worst-case reservations did not fit the campaign ceiling. The ceiling was raised by compare-and-set with an authorization note citing the owner's 100 USD limit.

## Paid runs in total

| Work | Runs | Known cost |
|---|---|---|
| tau2-bench baseline agent, 5 tasks | 5 | 0.10 USD |
| First set (prompt seed): A/A, fix, placebo | 198 | 5.23 USD |
| Pilots (tool description, roster) | 24 | 0.77 USD |
| Final set: A/A, fix (rejected by the guardrail bug), placebo, fix again | 384 | 17.68 USD |
| **Total** | 611 | **23.78 USD** |
