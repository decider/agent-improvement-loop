"""The study design reference and the design-study template stay true to ``StudyDesign``."""

import re
from pathlib import Path

import yaml

from improveloop.study import StudyDesign

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs" / "study-design.md"
TEMPLATE = ROOT / "skills" / "design-study" / "references" / "design-template.md"


def yaml_blocks(path: Path) -> list[str]:
    return re.findall(r"```yaml\n(.*?)```", path.read_text(encoding="utf-8"), re.DOTALL)


def required_fields() -> set[str]:
    return {name for name, f in StudyDesign.model_fields.items() if f.is_required()}


def test_minimal_example_in_the_reference_validates():
    design = StudyDesign.model_validate(yaml.safe_load(yaml_blocks(DOC)[0]))
    assert design.kind == "aa" and design.parent_revision == "CURRENT"


def test_reference_names_every_field():
    text = DOC.read_text(encoding="utf-8")
    missing = [name for name in StudyDesign.model_fields if f"`{name}" not in text]
    assert not missing, f"docs/study-design.md does not describe {missing}"


def test_design_study_template_matches_study_design():
    template = yaml.safe_load(yaml_blocks(TEMPLATE)[0])
    assert set(template) <= set(StudyDesign.model_fields), set(template) - set(StudyDesign.model_fields)
    assert required_fields() <= set(template), required_fields() - set(template)
