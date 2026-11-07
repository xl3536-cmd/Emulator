import hashlib
import json
from pathlib import Path

from .conditions import evaluate_condition, first_met, parse_duration, validate_condition
from .model import Refusal

BUNDLED_CASES = Path(__file__).parent / "contracts" / "condition-cases"


def check_cases(root=BUNDLED_CASES):
    root = Path(root)
    paths = sorted((p for p in root.rglob("*") if p.is_file() and not any(
        part.startswith(".") for part in p.relative_to(root).parts)), key=lambda p: p.relative_to(root).as_posix())
    digest, failures, counts = hashlib.sha256(), [], {"instant": 0, "dwell": 0, "durations": 0}
    for path in paths:
        relative = path.relative_to(root).as_posix()
        raw = path.read_bytes()
        digest.update(relative.encode() + b"\0" + raw + b"\0")
        if path.suffix != ".json":
            continue
        try:
            case = json.loads(raw)
            if case.get("id") != path.stem:
                raise Refusal("id differs from filename")
            group = relative.split("/")[0]
            counts[group] += 1
            if group == "instant":
                validate_condition(case["condition"])
                actual, expected = evaluate_condition(case["condition"], case["readings"]), case["expect"]
            elif group == "dwell":
                validate_condition(case["condition"])
                actual, expected = first_met(case["condition"], case["samples"], case.get("dwell")), case["expect_met_at"]
            else:
                try:
                    actual = parse_duration(case["input"])
                except Refusal:
                    actual = "error"
                expected = case.get("expect_seconds", case.get("expect"))
            if actual != expected:
                failures.append({"id": path.stem, "expected": expected, "actual": actual})
        except (ValueError, TypeError, KeyError) as exc:
            failures.append({"id": path.stem, "error": str(exc)})
    if any(count == 0 for count in counts.values()):
        failures.append({"id": "case-suite", "error": "instant, dwell and durations must all contain cases"})
    return {"hash": digest.hexdigest(), "passed": not failures, "counts": counts, "failures": failures}
