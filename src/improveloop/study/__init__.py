"""The evidence side of studies: census, design, verdict, promotion, held-out ledger, summaries.

Works only from run records, check results, index entries and the store. Makes
no model calls. Everything it decides is appended to the findings log, tagged
by ``kind``: census_registered, census, design_registered, verdict,
verdict_recheck, setup_rerun, promotion, promotion_confirmed and heldout_exposure (``evaluator_registered`` comes from
``improveloop.grading.grade_runs``).
"""

from .baseline import Baseline, find_baseline, first_verdicts, official_heads
from .calibrate import Calibration, calibrate, calibrate_study
from .census import Census, CensusRow, CensusSpec, CauseLabel, CauseRefused, Stage, label_cause, register_census, run_census
from .design import (ALPHA, COST_PER_PAIR, POWER, Guardrail, PrimaryMetric, StudyDesign, guardrail_problems, load_design,
                     plan, register)
from .evidence import StaleEvidence
from .heldout import evidence_class, exposures, is_exposed, log_exposure
from .power import (PowerCheck, PowerReport, Variance, check_power, detectable_effect, explicit_variance, pairs_needed,
                    power_report, required_pairs, run_costs, sizing_sd, smallest_detectable, variance_of)
from .reruns import SETUP_RERUN, SetupRerun, is_setup_fault, pair_is_setup_fault, setup_reruns
from .confirmation import borrowed_baseline, confirmation_problems
from .promotion import (PromotionConfirmation, PromotionRecord, PromotionRefused, confirm_promotion, confirmed_promotions,
                        promote, promotions)
from .summary import SampleSummary, summarize_runs, summarize_study
from .verdict import (DECISIONS, GuardrailResult, Recheck, Verdict, bootstrap_ci, compute_verdict, decide, logged_verdicts,
                      official_verdicts, open_rerun, paired_outcomes, rechecks, rerun_candidates, verdict)

__all__ = [
    "ALPHA", "POWER", "Baseline", "Calibration", "PowerCheck", "PowerReport", "Recheck", "Variance", "calibrate",
    "calibrate_study", "check_power", "compute_verdict", "detectable_effect", "explicit_variance", "find_baseline",
    "first_verdicts", "official_heads", "official_verdicts", "open_rerun", "rerun_candidates", "SETUP_RERUN",
    "SetupRerun", "is_setup_fault", "pair_is_setup_fault", "setup_reruns", "paired_outcomes", "pairs_needed", "power_report", "rechecks", "required_pairs",
    "run_costs", "sizing_sd", "smallest_detectable",
    "variance_of",
    "COST_PER_PAIR", "DECISIONS", "Census", "CensusRow", "CensusSpec", "CauseLabel", "CauseRefused", "Guardrail",
    "GuardrailResult", "PrimaryMetric", "guardrail_problems", "PromotionRecord", "PromotionRefused", "SampleSummary", "Stage",
    "StaleEvidence", "StudyDesign", "Verdict", "bootstrap_ci", "decide", "evidence_class", "exposures",
    "is_exposed", "label_cause", "load_design", "log_exposure", "logged_verdicts", "plan", "promote",
    "promotions", "register", "PromotionConfirmation", "borrowed_baseline", "confirm_promotion",
    "confirmation_problems", "confirmed_promotions", "register_census", "run_census", "summarize_runs", "summarize_study", "verdict",
]
