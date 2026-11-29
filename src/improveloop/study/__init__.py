"""The evidence side of studies: census, design, verdict, promotion, held-out ledger, summaries.

Works only from run records, check results, index entries and the store. Makes
no model calls. Everything it decides is appended to the findings log, tagged
by ``kind``: census_registered, census, design_registered, verdict, promotion
and heldout_exposure.
"""

from .census import Census, CensusRow, CensusSpec, CauseLabel, CauseRefused, Stage, label_cause, register_census, run_census
from .design import COST_PER_PAIR, Guardrail, PrimaryMetric, StudyDesign, guardrail_problems, load_design, plan, register
from .evidence import StaleEvidence
from .heldout import evidence_class, exposures, is_exposed, log_exposure
from .promotion import PromotionRecord, PromotionRefused, promote, promotions
from .summary import SampleSummary, summarize_runs, summarize_study
from .verdict import DECISIONS, GuardrailResult, Verdict, bootstrap_ci, decide, logged_verdicts, verdict

__all__ = [
    "COST_PER_PAIR", "DECISIONS", "Census", "CensusRow", "CensusSpec", "CauseLabel", "CauseRefused", "Guardrail",
    "GuardrailResult", "PrimaryMetric", "guardrail_problems", "PromotionRecord", "PromotionRefused", "SampleSummary", "Stage",
    "StaleEvidence", "StudyDesign", "Verdict", "bootstrap_ci", "decide", "evidence_class", "exposures",
    "is_exposed", "label_cause", "load_design", "log_exposure", "logged_verdicts", "plan", "promote",
    "promotions", "register", "register_census", "run_census", "summarize_runs", "summarize_study", "verdict",
]
