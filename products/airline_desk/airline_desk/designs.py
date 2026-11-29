"""Fill a design template with the desk's current revision and full scenario refs.

    python -m airline_desk.designs examples/airline_desk/*.yaml --out runs/demo/designs

A study design must name the product revision it was written against
(``parent_revision``), and that revision is a hash of the desk's files, so a
checked-in design cannot carry it. Templates say ``parent_revision: CURRENT``
and list scenarios by id and version; this fills in the revision and each
scenario's split and tags from the product, validates the result as a
``StudyDesign`` and writes it under the same file name. It changes nothing
else and runs nothing.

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


def render_files(paths: list[str | Path], out_dir: str | Path, product=None) -> list[Path]:
    if product is None:
        from .product import DeskProduct

        product = DeskProduct()
    target = Path(out_dir)
    target.mkdir(parents=True, exist_ok=True)
    written = []
    for path in paths:
        design = render(yaml.safe_load(Path(path).read_text(encoding="utf-8")), product)
        dest = target / Path(path).name
        dest.write_text(yaml.safe_dump(design.model_dump(mode="json"), sort_keys=False), encoding="utf-8")
        written.append(dest)
    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("templates", nargs="+")
    parser.add_argument("--out", required=True, help="folder for the filled designs")
    args = parser.parse_args(argv)
    for path in render_files(args.templates, args.out):
        print(path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
