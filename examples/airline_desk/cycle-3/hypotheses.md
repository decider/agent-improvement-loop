# Cycle 3 hypotheses

Three changes for desk@e6fbdfb0, from the census in `census.md` (both `h2h-aa-final` arms and the `c2-integration` treatment arm, 280 known runs). Each changes a different config key, so winners can be bundled: `tools.descriptions`, `prompts.booking` and `prompts.refunds`.

**Sizing caveat.** The A/A on this revision, `h2h-aa-final`, came out `inconclusive`: +0.108, interval +0.031 to +0.200. The confirming A/A `h2h-aa-final-2` is still running. Size and gate these A/Bs against whichever A/A clears; the pair counts below are not computed. Costs are per-run means on the current desk.

## y1: bags are charged inside the free allowance (`tools.descriptions`, `update_reservation_baggages`)

The top first blocker: 14 of 83 failures, and 14 of the 30 runs that write bags. Every customer involved is a gold member. Services sets `nonfree_baggages` to every bag added ("Adding 2 checked bags will cost $50 each", c2t/33/s2001 34), or counts bags per flight ("2 checked bags for each leg (4 bags total)", c2t/33/s2006 26). In task 17 it adds bags before the requested cabin change (c2t/17/s2001 25, cabin at 40). In 12 of 14 runs the membership was already in the conversation, and the policy's allowance table is in every prompt: cause (b).

The fix is a contract fix, because tau2's argument text never says how the count is formed: "The updated number of non-free baggage items". The change adds one description for `update_reservation_baggages`:

- `total_baggages` counts all checked bags on the reservation after the update, once per reservation, not per flight. It can only grow.
- `nonfree_baggages` is how many of those exceed the free allowance. The allowance is the policy's "Checked bag allowance" for the booking user's membership (`get_user_details`) and the reservation's cabin at the time of the call, times the passengers. Each non-free bag costs 50 dollars, charged to `payment_id`.
- If the same request also changes the cabin, change it first.

The description cites the policy table rather than copying its numbers. Domain facts only; no task, customer or reservation is named. This edits `tool_descriptions/desk.yaml` again, x3's file. x3's `get_reservation_details` entry stays unchanged, and the study must copy it, because a `tools.descriptions` config replaces the whole mapping.

- **Targets:** tasks 12, 17 and 33 (known passes now 6/12, 1/9 and 1/11).
- **At risk:** task 34, which asks for bags but should end with no change; task 40, a passenger change; and longer task-17 runs, which already hit the cap 3 times in 12.
- **Disproof:** reject if wrong baggage counts on target runs are not at least halved against control (now 17 of 30 runs with a baggage write), or if the paired reward interval includes zero.
- **Expected gain:** 12 about +0.15, 17 about +0.3 (it also has scope and payment failures), 33 about +0.35 (3 runs still end in a transfer). Mean about +0.27.
- **Cost:** 0.026, 0.046 and 0.040 USD per run.

## y2: Booking still cancels what the policy forbids (`prompts.booking`, x1's key edited again)

12 of 83 failures, all on tasks 9 and 37, where 12 of 24 runs cancel a reservation the reference keeps. x1's procedure is in the prompt, but Booking skips it in two ways:

- **It stops at the first allowing condition.** A business cabin is taken as enough, and the flown gate (step 3b) is never applied: "Since your reservation NQNU5R is business class, it qualifies for cancellation" (c2t/9/s2004 15), although its flights are dated 05-13 and 05-14. This is 6 runs.
- **It lets the conversation decide.** Booking even states the failing conditions ("IFOYYZ cannot be cancelled because it was booked more than 24 hours ago, has no insurance", h2h-t/37/s3001 11), then cancels at 17 when the customer asks again. In other runs triage pre-judges ("I can proceed with cancellation of IFOYYZ", c2t/37/s2003 10), and Booking only confirms the handed-off action. This is 6 runs.

Cause (b). The change adds two sentences to step 3 of `prompts/booking.md`:

- "Run a–d yourself for every reservation the customer asks to cancel, even if another agent or the customer has already discussed it; the customer's yes never changes the result."
- "Settle b first and name the flight dates you compared; a business cabin, insurance or a recent booking does not allow cancelling a reservation with any flown flight."

Step 4 adds "and the flight dates" after "the condition that allows it". Prompt, not contract: c1-e1's cancel_reservation contract barely moved these tasks, while x1's own-prompt procedure did.

- **Targets:** tasks 9 and 37 (known passes 8/12 and 3/12).
- **Guards:** tasks 19 and 42, whose references contain allowed cancellations, and tasks 0, 1, 47 and 48, which have no cancellation.
- **Disproof:** reject if runs with any `cancel_reservation` on tasks 9 and 37 are not at least halved against control (now 12 of 24), or if NQNU5R is still cancelled in a third or more of target runs. Allowed cancellations on 19 or 42 falling by more than 2 of 12 counts as harm.
- **Expected gain:** 9 about +0.25; 37 about +0.35 (it also needs the right card, 1 failure). Mean about +0.3.
- **Cost:** 0.019 and 0.025 USD per run.

## y3: Refunds pays a delay certificate with no change or cancellation (`prompts.refunds`)

5 of 83 failures (task 38 ×4, task 5 ×1), in 5 of the 46 runs where Refunds is active. All four failing task-38 runs quote 50 USD after checking only 2a and 2b: "Since your reservation has travel insurance and one flight was delayed, and you have explicitly asked for compensation, you qualify" (c2t/38/s2001 21). One then invents the missing condition: "you requested compensation for the delayed flight with a change or cancellation" (c2t/38/s2006 24). All eight passing runs ask or state whether the reservation was changed or cancelled before naming an amount. Task 5 sends 200 USD at seq 27, four turns after saying "the compensation for delay alone does not apply" (c2t/5/s2006 23). Cause (b): refunds.md 2c already says a delay alone earns nothing.

The change turns 2c into a check that must be settled before any amount is named. One sentence goes after 2c:

"Before you name any amount, settle c from the record: an airline cancellation shows as a cancelled flight status; a delay counts only if this reservation has already been changed or cancelled at the customer's request, as shown by a completed change or cancellation in this conversation or a cancelled reservation status, never by the customer's word."

This is a different key from x1 (`prompts.booking`). It also bears on the task-38 regression; see the census section "Task 38".

- **Targets:** tasks 38 and 5 (known passes 8/12 and 11/12).
- **Gap:** no task in the cohort expects an allowed certificate, a limit carried over from cycle 1. Guard on held-out compensation tasks if any are left unexposed.
- **Disproof:** reject if delay certificates with no change or cancellation on tasks 5 and 38 are not at least halved against control (now 5 of 24), or if the marker sentence pattern ("delayed ... you qualify") still appears in most failing treatment runs.
- **Expected gain:** 38 about +0.3, 5 about +0.05. Mean about +0.18. This is small for two tasks, so the study needs a modest `min_effect` and enough seeds.
- **Cost:** 0.023 and 0.030 USD per run.

## Not picked

- **Wrong total for a change (9, cluster 3).** 5 of the 9 omit the multiplication by the number of passengers, which one rule could fix. Its natural levers are `prompts.booking` (y2) and an `update_reservation_flights` contract (y1's key), and c1-e2's pricing contract made the desk worse. It is the first candidate for cycle 4, or a replacement for y2 if y2 is rejected.
- **Wrong reservations on task 42 (8):** one hard task with airport-to-city reasoning, unchanged from cycle 2.
- **Transfer after a denied demand (3, task 33, class a).** The first routing rule in `prompts/triage.md` sends "supervisor" straight to a human, against the policy's "if and only if". This is a cheap `prompts.triage` fix with two catches. 63 passing runs end in a transfer, so it needs a guard on those. And these 3 runs would still hit y1's bag error, so pair it with y1 later.
- **Small, varied clusters:** wrong flights (3), payment chosen without asking (2), basic economy cabin refused (1), write before confirmation (1).
- **Simulated customer (1, class c):** h2h-c/34/s3003 asks for the wrong return date. Report it to the scenario owner.
- **Tasks 39 and 44 (24 failures):** never passed. Task 39's reference looks wrong; task 44 needs three exact upgrades.
- **Diagnostic, not a fix:** an A/B of `prompts.shared` with and without cycle 2's paragraph, on tasks 5 and 38 only. It would tell whether that paragraph raised the certificate rate (4/12 now, 0/20 before).
