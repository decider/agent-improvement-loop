"""Write or check the JSON Schemas generated from the frozen interfaces.

python -m improveloop.schemas --write   # regenerate schemas/
python -m improveloop.schemas --check   # fail if schemas/ is out of date
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from .boundary import RunRequest
from .checks import CheckResult
from .levers import LeverManifest
from .records import RunRecord
from .store import IndexEntry

SCHEMAS = {"run_record": RunRecord, "levers": LeverManifest, "run_request": RunRequest,
           "check_result": CheckResult, "index_entry": IndexEntry}
ROOT = Path(__file__).resolve().parents[2] / "schemas"


def render() -> dict[str, str]:
    return {name: json.dumps(model.model_json_schema(), indent=2, sort_keys=True) + "\n" for name, model in SCHEMAS.items()}


def main(argv: list[str]) -> int:
    out = render()
    if "--write" in argv:
        ROOT.mkdir(exist_ok=True)
        for name, text in out.items():
            (ROOT / f"{name}.schema.json").write_text(text, encoding="utf-8")
        return 0
    stale = [n for n, t in out.items() if not (ROOT / f"{n}.schema.json").exists() or (ROOT / f"{n}.schema.json").read_text(encoding="utf-8") != t]
    if stale:
        print(f"out of date: {stale}; run python -m improveloop.schemas --write")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
