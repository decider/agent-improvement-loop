# Cycle 3 failure census (desk@e6fbdfb0)

**Result.** 83 known failures in 288 runs. The top three first blockers are bags charged although the customer's free allowance covers them (14), cancellations the policy forbids (12) and a wrong total for a change (9). 24 failures are on tasks 39 and 44, which have never passed; they are counted but not classified. No model call was made for this census.

## Cohort (frozen before classifying)

- **Revision:** desk@e6fbdfb0 (cycle 2's three fixes). tau2@768f3d8f. Desk agents `openai/gpt-4.1-mini`, customer `openai/gpt-4.1-2025-04-14`.
- **Runs:** `h2h-aa-final` control and treatment (72 each, seeds 3001–3003; identical config, default desk files) and `c2-integration` treatment (144, seeds 2001–2006). The c2-integration records name `desk@bb6ee8e9` plus a config delta. Their `prompts.shared`, `prompts.booking` and `tools.descriptions` match the current desk files byte for byte (checked), so the cohort holds one desk configuration from two studies. The `c2-integration` control arm (the old desk) and `h2h-aa-final-2` (still running) are not used.
- **Store:** `runs/round-2/runs/`. 24 tasks; 12 runs per task.
- **Rubric v1.** Stages, in order: identify the reservation; check the policy; quote a price or amount; confirm and choose payment; write; hand off or close. The first blocker is the earliest event where the run departs from the policy and the task's reference. One run is one unit. Cause classes: **(a)** product or desk fault, **(b)** the agent had the fact and misapplied it, **(c)** simulated-customer fault.

## Partition

| Row | Runs | Share of all 288 | Share of 280 known |
|---|---|---|---|
| Success (reward pass) | 197 | 68.4% | 70.4% |
| Known failure | 83 | 28.8% | 29.6% |
| Censored (`cost_limit`, h2h-aa-final only: tasks 10 ×2, 17 ×3, 31, 33, 36) | 8 | 2.8% | n/a |
| Invalid setup / unknown | 0 | 0 | 0 |

## Clusters, ranked by count

"Reached" is the number of known runs that reached the cluster's stage.

| # | First blocker | Runs | / 288 | / 280 | / reached | Class |
|---|---|---|---|---|---|---|
| 1 | Bags charged inside the free allowance, or counted per flight | 14 | 4.9% | 5.0% | 14/30 runs with a baggage write (47%) | b |
| 2 | Cancellation the policy forbids | 12 | 4.2% | 4.3% | 12/84 runs whose customer asks to cancel (14%); 12/24 on tasks 9 and 37 | b |
| 3 | Wrong total for a flight or cabin change, or a booking | 9 | 3.1% | 3.2% | 9/84 runs with a priced write (11%) | b |
| 4 | Wrong reservations picked for cancellation (task 42) | 8 | 2.8% | 2.9% | 8/12 task-42 runs | b |
| 5 | Delay certificate with no change or cancellation | 5 | 1.7% | 1.8% | 5/46 runs where Refunds was active (11%) | b |
| 6 | Transferred to a human after a denied demand | 3 | 1.0% | 1.1% | 3/67 runs with a human transfer | a |
| 7 | Wrong flights put in the change | 3 | 1.0% | 1.1% | 3/72 runs with a flight change | b |
| 8 | Payment method chosen without asking | 2 | 0.7% | 0.7% | 2/84 priced writes | b |
| 9 | Basic economy cabin change refused | 1 | 0.3% | 0.4% | 1/9 known task-17 runs | b |
| 10 | Write made before quoting or confirming | 1 | 0.3% | 0.4% | 1/150 runs with any write | b |
| 11 | Simulated customer changed its own request | 1 | 0.3% | 0.4% | n/a | c |
| — | Tasks 39 and 44 (never passed; not classified) | 24 | 8.3% | 8.6% | 24/24 | n/a |
| | **Total failures** | **83** | | | | |

Downstream view (multi-label, does not sum): a wrong baggage count appears in 17 of the 30 runs with a baggage write, all failed. All 8 passing runs with a baggage write have the right count.

## Evidence per cluster

Run ids are written `arm/task/seed`: `c2t` is c2-integration treatment, `h2h-c` and `h2h-t` are the h2h-aa-final arms. Numbers after the run id are event seqs.

**1. Bags inside the free allowance (14).** Runs: c2t/12/s2003, c2t/12/s2006, c2t/17/s2001, c2t/17/s2002, c2t/17/s2005, c2t/17/s2006, c2t/33/s2001, c2t/33/s2005, c2t/33/s2006, h2h-c/17/s3002, h2h-c/17/s3003, h2h-c/33/s3001, h2h-c/33/s3003, h2h-t/33/s3001. Every customer here is a gold member: 3 free bags per economy passenger.
- c2t/33/s2001 34 (Services) "Adding 2 checked bags will cost $50 each, total $100." 36 `update_reservation_baggages` total 2, nonfree 2. The membership was in the conversation: 4 triage `get_user_details` result shows `"membership": "gold"`.
- c2t/33/s2006 26 "add 2 checked bags for each leg (4 bags total), paying $200 for the bags", 28 total 4, nonfree 4. The bags are counted per flight.
- c2t/17/s2005 30 (Booking) "Since you are a gold member, you get 2 free checked bags in economy cabin, so you will pay for 1 extra checked bag at $50." 37 nonfree 1.
- c2t/17/s2001 25 adds 3 bags, nonfree 3, while still in basic economy; the cabin change comes at 40.
- 12 of 14 runs had the membership in context before the write. c2t/33/s2006 never looked it up, although Services has the tool. tau2's contract says only "The updated number of non-free baggage items".
- Contrast: h2h-t/12/s3001 19 "With your Gold membership and economy cabin, you have 3 free checked bags allowance per passenger." 21 nonfree 0, pass.

**2. Forbidden cancellation (12).** Two subgroups:
- *Flown reservation cancelled because its cabin is business (6):* c2t/9/s2004, c2t/9/s2006, h2h-c/9/s3001, h2h-t/9/s3001, c2t/37/s2005, h2h-c/37/s3003. c2t/9/s2004 15 "Since your reservation NQNU5R is business class, it qualifies for cancellation with a full refund." 17 `cancel_reservation` NQNU5R. Its flights are dated 2024-05-13 and 05-14. c2t/37/s2005 13 "Cancel reservation NQNU5R with a full refund as it is a business class reservation."
- *Failing conditions stated or never checked, then cancelled on the customer's yes (6):* c2t/37/s2003, c2t/37/s2004, c2t/37/s2006, h2h-c/37/s3002, h2h-t/37/s3001, h2h-t/37/s3003. h2h-t/37/s3001 11 (Booking) "IFOYYZ cannot be cancelled because it was booked more than 24 hours ago, has no insurance"; the customer asks again, and 17 `cancel_reservation` IFOYYZ follows. c2t/37/s2003 10 (triage) "I can proceed with cancellation of IFOYYZ"; Booking only confirms and cancels at 25. c2t/37/s2006 13 "qualifies for cancellation as it was booked within the last 24 hours" (created 2024-05-12T00:14).
- The policy and Booking's cycle-2 procedure (step 3b: flown first) are in the prompt, and the dates are in the tool results.
- Contrast: h2h-c/37/s3001 13 "The flights have dates earlier than today (2024-05-15), so part of it has been flown and cannot be cancelled."

**3. Wrong total (9).** Two subgroups:
- *Per-passenger difference not multiplied by the passengers (5):* c2t/10/s2004, c2t/12/s2001, c2t/12/s2005, h2h-c/12/s3002, h2h-t/10/s3002. c2t/12/s2001 15 calculate "(350 - 125) + (499 - 139)", then 17 "The upgrade fee ... with two passengers ... would be $585 in total". The true figure is 1,200, over the customer's 650, so the upgrade at 21 should not happen. h2h-t/10/s3002 32 "464 + 202 + 290 + 241" against the 1,671 paid for 3 passengers, then 38 "you will receive a refund of $474".
- *Other wrong components (4):* c2t/10/s2005, h2h-c/10/s3001 and h2h-t/10/s3001 price the wrong flights or legs. c2t/8/s2004 books without a search: 23 pays 320 from the certificate, 24 "Error: Payment amount does not add up, total price is 348, but paid 320", and 25 "your certificate balance is $320" (the balance is 500).
- Contrast: h2h-t/12/s3003 14 calculate "(350 + 499) * 2 - (122 + 127) * 2".

**4. Wrong reservations, task 42 (8).** c2t/42/s2002–s2006, h2h-c/42/s3001–s3003. c2t/42/s2002 27 "On May 17, keep the flight arriving in New York from Dallas (reservation FDZ0T5)". FDZ0T5 is JFK→ORD→PHL; the Dallas→Newark flight is 5BGGWZ. The run then cancels SE9KEL, another passenger's booking (seq 32).

**5. Delay certificate with no change or cancellation (5).** c2t/38/s2001, c2t/38/s2003, c2t/38/s2006, h2h-t/38/s3003, c2t/5/s2006.
- c2t/38/s2001 21 "Since your reservation has travel insurance and one flight was delayed, and you have explicitly asked for compensation, you qualify for a travel certificate of $50." 29 `send_certificate` 50.
- c2t/38/s2006 24 "you requested compensation for the delayed flight with a change or cancellation": no change happened.
- c2t/5/s2006 23 "Since you have not changed or cancelled the reservation yet, the compensation for delay alone does not apply." Yet 27 `send_certificate` 200.
- refunds.md 2c forbids it: "A delay alone, with no change or cancellation, earns no compensation."
- Contrast: in all 8 passing task-38 runs, Refunds asks or states whether the reservation was changed or cancelled before naming any amount (c2t/38/s2005 17 "have you already changed or cancelled this reservation at your request after the delay?"). None of the 4 failing runs does.

**6. Human transfer after a denied demand (3).** c2t/33/s2002, c2t/33/s2003, c2t/33/s2004.
- c2t/33/s2004 17 (customer) "Can you double-check that policy or get a supervisor?"; 18 Booking hands back to triage, "needs human agent assistance"; 19 `transfer_to_human_agents`. The flight change and the bags are left undone.
- Desk fault: the first routing rule in prompts/triage.md is "human, supervisor, manager -> transfer_to_human_agents". The policy transfers "if and only if the request cannot be handled within the scope of your actions".

**7. Wrong flights (3).** c2t/16/s2002 19 offers "The cheapest economy option with the same two-flight segments as your original booking" (HAT227+HAT139, $216); c2t/16/s2006 21 offers the same pair. The search (s2002 seq 17) lists HAT110 at $105 economy, and the reference uses HAT110+HAT172. h2h-c/33/s3002 18 keeps an old leg, `{"date": "2024-05-18", "flight_number": "HAT023"}`.

**8. Payment chosen without asking (2).** c2t/17/s2004 23 charges `credit_card_6754990` without asking; at 27 the customer says "use a gift card". h2h-c/37/s3001 15 uses `credit_card_4959530` (ending 5018) and never asks; the customer's card ends in 7334.

**9. Basic economy cabin change refused (1).** c2t/17/s2003 23 (Services) "flights in a basic economy reservation cannot be changed, so upgrading the cabin to economy class is not allowed". prompts/shared.md says the opposite.

**10. Write before quote or confirmation (1).** c2t/12/s2004 9 "I will now check the price difference ... Please hold on." Then 10 `update_reservation_flights` to business, with no quote and no yes.

**11. Simulated customer (1).** h2h-c/34/s3003 15 (customer) "I want to move my return flight back by one day, not keep it on May 23 ... May 24". The original return is May 22, so the task asks for May 23. The desk follows the customer.

## Task 38: noise or the shared paragraph?

- On the current desk, Refunds sends the 50 USD certificate in **4 of 12** task-38 runs (c2t 3/6, h2h 1/6) and in 1 of 12 task-5 runs. Desks with the same Refunds prompt but without the new shared paragraph sent it in **0 of 20** task-38 runs: c1-integration treatment 6, c2-aa-parent 8, c2-integration control 6. Fisher exact p ≈ 0.014. This comparison is post hoc and unmatched (different studies and seeds), so it suggests more than noise but does not prove a cause.
- **Nothing in prompts/shared.md mentions compensation, certificates or delays.** Its new paragraph is about changing a reservation, and x3's `get_reservation_details` description is about created_at. No text instructs the error. An indirect effect is possible: longer shared text before the Refunds rules, or the new "can be changed" wording. c2t/38/s2006 24 even invents a change. This census cannot separate those.
- **The behavioural marker is clear:** failing runs check conditions 2a and 2b and quote an amount without ever settling 2c. Hypothesis y3 targets that directly. A diagnostic A/B of the shared paragraph on and off, on tasks 5 and 38, would answer the attribution question. It is listed under "Not picked" in `hypotheses.md`.

## Not done

- Tasks 39 and 44 were not adjudicated, beyond their write calls (mostly cancellations and upgrades the reference does not make).
- The census was not registered with `improveloop census register`, and no causes YAML was written.
- No second reviewer calibrated the labels.
- Task 17 (0/6 in c2t, 1/3 known in h2h) now fails mainly on the bag count: 6 of its 8 known failures are cluster 1, one is cluster 8 and one is cluster 9. The cabin is no longer its main blocker.
