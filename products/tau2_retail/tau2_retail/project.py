"""The retail product as an improveloop project: the product plus the graders that judge it.

    improveloop study run DESIGN.yaml --project tau2_retail.project --root runs/

Graders:

- ``product:reward`` (outcome, primary): tau2's reward, 1.0 when every part of
  the task's reward basis passed.
- ``product:db_match`` (outcome): the end database equals the reference one.
- ``catalogue_unchanged`` (invariant): no run may change a product record.
  The agent's tools only change orders and users; an edit to the catalogue
  would be wrong data changed. Read from the record's ``state_change`` event,
  because the retail database is too large to keep inline.

Protected: graders live here.
"""

from __future__ import annotations

from improveloop.grading import InvariantGrader, Violation, product_check_graders
from improveloop.loop import Project

from .product import PRODUCT_ROOT, RetailProduct

CHECKS = ("reward", "db_match")
PROTECTED_TABLES = ("products/",)


def catalogue_changes(record):
    for event in record.events:
        if event.kind != "state_change":
            continue
        for change in (event.data or {}).get("changes") or []:
            path = str(change.get("path", ""))
            if path.startswith(PROTECTED_TABLES):
                yield Violation(detail=f"{change.get('op')} {path}", seq=event.seq)


def graders():
    return (*product_check_graders(CHECKS), InvariantGrader("catalogue_unchanged", catalogue_changes))


def project() -> Project:
    # roles=("agent",): every run needs one agent route; the product checks the user route itself.
    return Project(product=RetailProduct(), graders=graders(), source_dir=PRODUCT_ROOT, roles=("agent",))
