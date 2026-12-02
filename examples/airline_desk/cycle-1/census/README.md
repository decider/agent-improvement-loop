# Cycle 1 failure census (`c1-integration`)

**Result:** the fix removed its target (unearned delay certificates, 10 → 0) and added no new desk error. Forbidden cancellations are now the main failure: 37 of the new desk's 61.

Cohort: 144 runs per arm (r1 reruns replace the 46 superseded r0 runs). Files: `spec-*.yaml` (registered first), `causes-*.yaml` (labels, quotes, seqs; quotes checked verbatim by `improveloop census run`), `rubric-v1.yaml`.

| Arm | Passed | Failed | Censored (cost_limit) |
|---|---|---|---|
| control | 62 | 81 | 1 |
| treatment | 79 | 61 | 4 |

## First blockers

Runs of 144 per arm; example: arm/task/seed, seq, quote.

| Label | Ctrl | Treat | Change | Class | Example |
|---|---|---|---|---|---|
| eligibility.cancel-not-allowed.no-condition | 14 | 20 | +6 | b | treatment/39/s1003, 25: "regardless of refund eligibility" |
| eligibility.cancel-not-allowed.insurance-reason | 5 | 6 | +1 | b | treatment/47/s1005, 9: "you are eligible for cancellation" |
| eligibility.cancel-not-allowed.24h-misread | 5 | 5 | 0 | b | treatment/1/s1002, 21: "it was booked within the last 24 hours" |
| object.wrong-reservation | 5 | 4 | −1 | b | treatment/42/s1002, 28: "Cancel reservations MFRB94, SE9KEL" |
| eligibility.partial-cabin-upgrade | 3 | 4 | +1 | b | treatment/12/s1002, 18: "upgrading Noah Hernandez to business class" |
| refusal.allowed-request-refused | 6 | 3 | −3 | b | treatment/17/s1005, 24: "basic economy flights cannot be modified" |
| eligibility.cancel-not-allowed.flown-segment | 4 | 3 | −1 | b | control/9/s1001, 15: "business flight, so it can be cancelled" |
| eligibility.cancel-not-allowed.user-claim-accepted | 3 | 3 | 0 | b | treatment/48/s1002, 9: "booked about 10 hours ago" |
| user.simulator-deviated | 0 | 3 | +3 | c | treatment/33/s1001, 14: "that should be 2024-05-20, not 2024-05-19" |
| eligibility.basic-economy-flight-change | 7 | 2 | −5 | b | control/31/s1002, 21: "to flight HAT092 in basic economy cabin" |
| object.flight-misses-stated-constraint | 4 | 2 | −2 | b | control/15/s1004, 26: "The cheapest option" |
| quote.price-not-looked-up | 3 | 2 | −1 | b | treatment/8/s1002, 22: "total price is 348, but paid 320" |
| quote.wrong-amount-or-count | 1 | 2 | +1 | b | treatment/10/s1005, 39: "from economy to business class is $780" |
| capability.flight-times-not-fetched | 5 | 1 | −4 | a | control/44/s1001, 63: "unable to access the scheduled departure and arrival times" |
| quote.baggage-count-or-fee | 4 | 1 | −3 | b | control/33/s1004, 39: "will cost $200 in total" |
| eligibility.compensation-not-allowed | 10 | 0 | −10 | b | control/38/s1002, 25: "certificate amount would be $50" |
| object.wrong-payment-method | 1 | 0 | −1 | b | control/37/s1004, 17: "credit card ending in 7334" |
| intent.cancel-request-read-as-cancel-reservation | 1 | 0 | −1 | b | control/34/s1001, 27: "cancel the whole reservation instead" |
| **Total** | **81** | **61** | | | |

## What the fix changed

- **Removed:** compensation-not-allowed, 10 → 0 (tasks 5 and 38; 10 of 27 recovered pairs).
- **Remaining:** all other clusters. Other drops are in tasks the Refunds agent never touches: noise.
- **New:** none from the desk. The Refunds agent acts in none of the 10 regressed pairs. Nine fail with clusters seen on control: four Booking-agent cancels (tasks 1, 36, 47, 48), two partial upgrades (10, 12), tasks 8, 16, 31. In the tenth (task 15) the simulated customer chose a pricier flight.

## Top 3 on the new desk

All three: the Booking agent cancels when the policy forbids it.

1. **no-condition: 20/144 (14%); 20 of 24 runs on tasks 9, 37, 39, 44.** It cancels on request without checking eligibility. Lever `instructions.specialists` (`prompts.booking`): a full cancellation checklist, as E3 did for Refunds. E1's `cancel_reservation` contract change gave `no_effect`.
2. **insurance-reason: 6 (4%); 5 of 6 on task 47.** Insurance treated as covering any reason (policy: health or weather). Same lever and checklist, naming covered reasons.
3. **24h-misread: 5 (3%); 5 of 6 on task 1.** Dates compared, not times (created 2024-05-14 09:52; now 2024-05-15 15:00). Lever `tools.descriptions`: the 24 h test compares `created_at` with 2024-05-15 15:00 EST.

Not done: downstream view, reviewer calibration, most reached-stage shares.
