# Round 2: a powered test of the write-contract candidate

**Outcome: `no_effect`, not promoted.** The candidate raised reward by +0.140 (interval +0.070 to +0.219) over 114 known pairs. The interval excludes zero, but the mean sits just inside the A/A noise band of 0.149. The product is unchanged. Spend: 10.17 USD of the 16 USD campaign (A/A 4.40, A/B 5.76), 420 runs, no unknown costs.

## Setup

- Product: default `products/airline_desk`, one revision for both studies (`desk@090b5143…`). It differs from round 1's, so everything ran in a fresh store, `runs/round-2`.
- Models: desk `openai/gpt-4.1-mini` (role agent); customer `openai/gpt-4.1-2025-04-14` (role user, pinned).
- Tasks: round 1's 15 write-contract tasks: 11 with a forbidden-write failure, plus 4 guardrail tasks where allowed writes must happen. All are dev tasks with no facts to communicate.
- Campaign `round-2`, `--max-usd 16`, never raised. Designs, each committed before it ran: `examples/airline_desk/round-2/`.

## A/A (`r2-aa-targets`)

- 15 tasks × 6 fresh seeds = 90 pairs, 180 runs. 90 rather than 96 gives every task whole seeds.
- `max_cost_usd: 0.05`, a 9.0 USD worst case. The engine's suggested 0.12 (3 × p95) would reserve 21.6 USD, more than the campaign.
- Result: 87 known pairs, 3 censored at the cap. 11 recovered, 6 regressed, 70 unchanged. Mean +0.057, interval −0.034 to +0.149, `no_effect`. **Band 0.149.** Cost 4.40 USD (0.0245 per run).
- The band was larger than planned. With 17/87 pairs discordant, 1.96 standard errors alone is about 0.09; the chance mean of +0.057 added the rest. My pre-run simulation from round 1's spread gave a 90-pair A/A about a 50% chance of keeping 0.15 detectable.

## Power calculation

`improveloop power --study r2-aa-targets` (sizing sd 0.483; discordance upper bound 0.234):

| min_effect | Known pairs | Cost |
|---|---|---|
| 0.15 | 774,347 (barely above the band) | impossible |
| 0.18 | 289 | 14.63 USD |
| 0.20 | 109 | 5.53 USD |

About 9.6 USD of the approval was left (11.60 under the ceiling). So 0.20 was the smallest effect the budget could power. I pre-registered `min_effect: 0.20` before any A/B run. Plan: 15 tasks × 8 fresh seeds = 120 pairs, about 116 known. `max_cost_usd: 0.048` keeps the worst case at 11.52 USD (campaign total at most 15.92).

## A/B (`r2-ab-write-contracts`)

The round-1 delta was used unchanged (`tools.descriptions` for the three write tools), seeds 601–608, with no interim verdict.

| | Value |
|---|---|
| Pairs | 120 planned, 114 known, 6 censored (control 2, treatment 4), 0 invalid or unknown |
| Recovered / regressed / unchanged | 18 / 2 / 94 |
| Pass rate | control 44/118 (37%), treatment 60/116 (52%) |
| Mean paired difference | **+0.140**, interval **+0.070 to +0.219** |
| Band; power | 0.149; needed 109 known pairs, had 114 |
| Guardrails | cost per pair −0.0004 USD (tolerance +0.01) and `db_match` +0.140: both pass |
| Decision | **`no_effect`** (inside the A/A noise band) |
| Cost | 5.76 USD |

- Post hoc, by task: 14 recovered and 1 regressed on the 11 target tasks; 4 recovered and 1 regressed on the 4 guardrail tasks.
- All censoring was at the cost cap (treatment 4, control 2): too few runs to explain the result.

## Forbidden writes

This diagnostic was declared in the A/B design and not used in the decision. It counts runs that call a write tool with a key argument (reservation id, or user id for `send_certificate`) that matches no expected action of that tool in the τ² task. On round 1's runs it gives 27→18 and 25→20 of 45, close to the hand counts.

| Study | Control | Treatment |
|---|---|---|
| `r2-aa-targets` | 55/90 (61%) | 51/90 (57%) |
| `r2-ab-write-contracts` | 68/120 (57%) | **53/120 (44%)** |

The contracts cut forbidden writes for the third time, here by about a quarter. Most target runs still make one.

## Next

- The effect looks real but small: +0.14 here, +0.067 in round 1's confirmation. The registered rule says `no_effect`, and that stands.
- A fair retest needs a band near 0.07. One way is an A/A of about 170 pairs (the engine's hint for 0.15), about 8.4 USD, plus a fresh 110-pair A/B, about 5.4 USD. That is more than the 5.83 USD left under the ceiling.
- The remaining forbidden writes come from date and time arithmetic on facts the agent already has. Supplying that time data needs the environment's owner.

## Skill and engine gaps

1. **The band depends on the A/A's chance mean.** It is the larger interval edge, so a chance +0.057 added about 0.06. That turned an A/B whose interval excludes zero into `no_effect`. No tool sizes an A/A for a reliable band; I simulated it by hand. `aa_size_hint` appears only in a refusal message, not in `improveloop power`.
2. **The suggested cap does not fit the campaign.** At 3 × p95 the A/A alone would exceed 16 USD. I chose caps near 2 × p95, which censored 9 of 420 runs. No tool plans the A/A and A/B together under one ceiling.
3. **Stores are not isolated.** While my A/B was finishing, another session started cycle-1 studies (`c1-e2-search-price-contract`, `c1-e3-refunds-prompt`) in `runs/round-2` under its own 7 USD campaigns. Nothing warned. Their A/Bs can cite my A/A, and campaign ceilings do not cap spend across a store.
4. **No mechanism counts.** I counted forbidden writes and per-task tables with a scratch script.
