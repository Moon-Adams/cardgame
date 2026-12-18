"""Native rule project 1.2.0 file validation."""
from copy import deepcopy
from decimal import Decimal
from pathlib import Path
import json
import runpy
import sys
from jsonschema import Draft202012Validator, ValidationError

ROOT = Path(__file__).resolve().parent
old = runpy.run_path(str(ROOT.parent / "1.1.0" / "validate.py"))
read_json = old["read_json"]


def validate(document):
    schema = json.loads((ROOT / "rules-project.schema.json").read_text(encoding="utf-8"))
    try:
        Draft202012Validator(schema).validate(document)
    except ValidationError as error:
        raise ValueError(f"{error.json_path}: {error.message}") from error
    copy = deepcopy(document)
    copy["formatVersion"] = "1.1.0"
    layout = copy["document"].get("presentation") or {}
    for i, element in enumerate(layout.get("elements", [])):
        for field in ("x", "y", "width", "height"):
            n = element[field]
            if abs(n) > old["SAFE_INTEGER"] or Decimal(repr(float(n))) != Decimal(str(n)):
                raise ValueError(f"document.presentation.elements[{i}].{field}")
            # Check every remaining value with the frozen file validator.
            element[field] = 1
    old["validate"](copy)


if __name__ == "__main__":
    validate(read_json(Path(sys.argv[1]).read_text(encoding="utf-8-sig")))
    print("PASS")
