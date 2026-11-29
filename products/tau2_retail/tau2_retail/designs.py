"""Fill a design template with the retail product's current revision and full scenario refs.

    python -m tau2_retail.designs products/tau2_retail/studies/*.yaml --out runs/retail/designs

A design must name the exact revision it was written against, and the
revision is a hash of the product's files, so a checked-in template says
``parent_revision: CURRENT`` and lists scenarios by id and version. This fills
in the revision and each scenario's split and tags, validates the result as a
``StudyDesign`` and writes it under the same file name. It runs nothing.

The filling is the engine's (``improveloop.loop.fill_design``): ``improveloop study
run`` accepts a ``CURRENT`` template directly. This writes the filled design to
keep or review, and also refuses a scenario the product does not have.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

import yaml

from improveloop.loop import SCENARIO_LISTS, fill_design
from improveloop.study import StudyDesign


def render(template: dict[str, Any], product) -> StudyDesign:
    known = {(s.id, s.version) for s in product.scenarios()}
    for key in SCENARIO_LISTS:
        for ref in template.get(key) or []:
            if (ref["id"], ref.get("version", 1)) not in known:
                raise ValueError(f"{key}: no scenario {ref['id']} v{ref.get('version', 1)} in {product.name}")
    return StudyDesign.model_validate(fill_design(template, product))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("templates", nargs="+")
    parser.add_argument("--out", required=True, help="folder for the filled designs")
    args = parser.parse_args(argv)
    from .product import RetailProduct

    product = RetailProduct()
    target = Path(args.out)
    target.mkdir(parents=True, exist_ok=True)
    for path in args.templates:
        design = render(yaml.safe_load(Path(path).read_text(encoding="utf-8")), product)
        dest = target / Path(path).name
        dest.write_text(yaml.safe_dump(design.model_dump(mode="json"), sort_keys=False), encoding="utf-8")
        print(dest)
    return 0


if __name__ == "__main__":
    sys.exit(main())
