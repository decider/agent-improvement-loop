"""The airline desk as an improveloop project: the product plus the graders that judge it.

    improveloop study run DESIGN.yaml --project airline_desk.project --root runs/

Graders are the product's own checks, passed through: tau2's ``reward`` (the
primary outcome) and its ``db_match`` (end database equals the reference). The
source directory is the desk's product folder, the root its levers file's
paths are relative to, so ``--changed-from`` and the queue's source pin cover
the prompts and rosters as well as the code.

Protected: graders live here.
"""

from __future__ import annotations

from improveloop.grading import product_check_graders
from improveloop.loop import Project

from .product import PRODUCT_ROOT, DeskProduct

CHECKS = ("reward", "db_match")


def project() -> Project:
    # roles=("agent",): every run needs exactly one agent route. The user route is
    # checked by the product before any model call (pinned model, or scripted/user).
    return Project(product=DeskProduct(), graders=tuple(product_check_graders(CHECKS)),
                   source_dir=PRODUCT_ROOT, roles=("agent",))
