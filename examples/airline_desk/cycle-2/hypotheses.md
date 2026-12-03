# Cycle 2 hypotheses

Three changes for desk@bb6ee8e9, from the `c1-integration` treatment census and its runs. Each changes a different config key, so winners can be bundled. Sizes are estimates from `c1-aa-parent`; re-size against `c2-aa-parent`.

## x1: Booking cancels what the policy forbids (`prompts.booking`)

No cancellation is allowed on tasks 9, 37 and 47, yet 17 of 18 runs cancel something. Booking has the facts but treats the conditions as rules for a free cancellation and offers a paid one ("with fees applied"). It skips the flown test: NQNU5R, flown on 13–14 May, is cancelled in 12 of 12 runs. It also treats insurance as covering any reason. Its prompt has no cancellation procedure. The fix adds one step:

- the tool always refunds in full;
- a flown reservation cannot be cancelled;
- one of four conditions must hold, each read from the reservation.

Cycle 1's tool contract with these rules barely moved these tasks; the Refunds agent's own prompt fixed its targets. Targets 9, 37, 47; `min_effect` 0.25; 69 pairs; about 2.9 USD.

## x2: the change rules are applied too widely or too narrowly (`prompts.shared`)

Booking and Services read "basic economy flights cannot be modified" as also forbidding cabin and passenger changes, so task 17 has failed in all 20 runs. On task 31 the same rule is skipped and a basic economy flight is changed. Booking also offers a cabin upgrade for one passenger, but the cabin belongs to the whole reservation. One shared paragraph states what each rule covers. Shared, because two agents misread it and x1 uses `prompts.booking`. Targets 12, 17, 31; `min_effect` 0.30; 57 pairs; about 3.4 USD.

## x3: the 24-hour test ignores created_at (`tools.descriptions`)

On task 1 the agent compares calendar dates ("created on 2024-05-14 and today is 2024-05-15"). On task 48 it accepts the customer's "10 hours ago" although the booking was made on 2 May. The `get_reservation_details` contract does not say what created_at is. The new description gives created_at's clock and the 24-hour boundary (2024-05-14T15:00:00), and says to use created_at rather than the customer's word. x1 names the condition; x3 fixes how the data is read. Targets 1, 48; `min_effect` 0.25; 68 pairs; about 2.5 USD.

## Not picked

- **Wrong reservation (task 42, 4 failures):** one hard task. Part of it is forbidden cancellations that x1 covers. The rest is wrong airport-to-city reasoning.
- **Wrong prices and counts (tasks 8, 10, 33; 5 failures):** a different cause in each task, and cycle 1's pricing contract made the desk worse.
- **Tasks 39 and 44:** neither has ever passed (0 of 44 runs). Task 39's reference cancels a booking the policy seems to forbid; report it to the scenario owner. Task 44 also needs three exact upgrades.
- **Simulator deviations (3):** the simulated customer's fault (class c), so no desk lever applies.
- **Task 10:** left out of x2. Its other failures are wrong totals, and its runs are costly and often censored.

## Outcome (3 December 2026)

All three promoted against `c2-aa-parent`, sized on its 91 known pairs: x1 +0.485, x2 +0.392, x3 +0.529. Together in `c2-integration` (`integration.yaml`): +0.126 on all 24 tasks, interval +0.042 to +0.210, pass rate 76/143 → 95/144. All three are now in the desk (`e6fbdfb0`). x2 did not fix task 17 (0 of 19 in both arms); its gain came from tasks 12 and 31. Write-up: `docs/cycles.md`.
