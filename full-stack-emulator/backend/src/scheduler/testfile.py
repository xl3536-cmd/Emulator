from dataclasses import dataclass
import re

import yaml

from .conditions import parse_duration, validate_condition
from .model import Refusal


class UniqueSafeLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        pairs = self.construct_pairs(node, deep=deep)
        result = {}
        for key, value in pairs:
            if key in result:
                raise Refusal(f"duplicate YAML key {key!r}")
            result[key] = value
        return result


@dataclass(frozen=True)
class Procedure:
    name: str
    steps: tuple
    content_hash: str
    factor: int
    text: str
    document: dict


def load_procedure(text, filename, source=True):
    match = re.search(r"__([a-f0-9]{8,64})\.ya?ml$", filename, re.I)
    if not match:
        raise Refusal("test filename must end in __<library content hash>.yaml")
    try:
        if any(isinstance(token, yaml.tokens.AliasToken) for token in yaml.scan(text)):
            raise Refusal("YAML aliases are not supported in procedures")
        document = yaml.load(text, Loader=UniqueSafeLoader)
    except (yaml.YAMLError, TypeError) as exc:
        raise Refusal(f"invalid YAML: {exc}") from exc
    if not isinstance(document, dict) or document.get("schema_version") != 1:
        raise Refusal("test must use schema_version: 1")
    accelerated = document.get("accelerated") or {}
    if not isinstance(accelerated, dict):
        raise Refusal("accelerated metadata must be a mapping")
    if "name" in document and (not isinstance(document["name"], str) or not document["name"].strip()):
        raise Refusal("test name must be nonempty text")
    if source and document.get("accelerated"):
        raise Refusal("build the step map from the source YAML, never the accelerated copy")
    steps = document.get("steps")
    if not isinstance(steps, list) or not steps:
        raise Refusal("test requires a nonempty steps list")
    for index, step in enumerate(steps):
        try:
            if not isinstance(step, dict) or step.get("kind") not in ("note", "action", "wait", "condition"):
                raise Refusal("unknown step kind")
            if step["kind"] == "wait":
                parse_duration(step.get("duration"))
            elif step["kind"] == "condition":
                validate_condition(step)
                parse_duration(step.get("timeout"))
                if step.get("dwell") is not None:
                    parse_duration(step["dwell"])
            elif step["kind"] == "action":
                if not isinstance(step.get("actuator"), str) or not isinstance(step.get("target", {}), dict):
                    raise Refusal("action requires an actuator and a target mapping")
        except (ValueError, TypeError) as exc:
            raise Refusal(f"step {index}: {exc}") from exc
    if document.get("condition_temperature_unit", "C") != "C":
        raise Refusal("recorded RTDs are °C; condition_temperature_unit must be C")
    factor = accelerated.get("factor", 1)
    if type(factor) not in (int, float) or factor not in (1, 10, 30, 60):
        raise Refusal(f"unsupported speed factor {factor!r}")
    return Procedure(document.get("name", filename), tuple(steps), match[1].lower(), int(factor), text, document)


def select_run_procedure(source, run_text=None, run_filename=None):
    if not run_text:
        return source
    run = load_procedure(run_text, run_filename or "", source=False)
    accelerated = run.document.get("accelerated", {})
    if accelerated.get("source_hash") != source.content_hash or run.factor == 1:
        raise Refusal("accelerated YAML does not identify the loaded source hash")
    if len(source.steps) != len(run.steps):
        raise Refusal("accelerated YAML step count differs from source")
    for index, (original, scaled) in enumerate(zip(source.steps, run.steps)):
        left, right = dict(original), dict(scaled)
        # Acceleration appends sampling advisories to notes, not executable fields.
        left.pop("note", None)
        right.pop("note", None)
        # The library serializer materializes optional empty targets.
        if left.get("kind") == "action":
            left.setdefault("target", {})
            right.setdefault("target", {})
        for key in ("duration", "timeout", "dwell"):
            if key in left:
                a, b = parse_duration(left.pop(key)), parse_duration(right.pop(key, None))
                if abs(a / run.factor - b) > 1e-6:
                    raise Refusal(f"accelerated step {index}: {key} is not source / factor")
        if left != right:
            raise Refusal(f"accelerated step {index} differs from source")
    return run
