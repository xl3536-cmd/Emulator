"""Independent evaluator, checked against the shared cases at every load."""
import math
import re

from .model import Refusal


def number(value):
    if value is None or isinstance(value, bool) or (isinstance(value, str) and not value.strip()):
        return None
    try:
        result = float(value)
        return result if math.isfinite(result) else None
    except (ValueError, TypeError, OverflowError):
        return None


def parse_duration(value):
    if isinstance(value, bool):
        raise Refusal("boolean is not a duration")
    match = re.fullmatch(r"(\d+(?:\.\d+)?|\.\d+)\s*(s|sec|secs|second|seconds|m|min|mins|minute|minutes|h|hr|hrs|hour|hours)?", str(value).strip(), re.I)
    if not match:
        raise Refusal(f"invalid duration {value!r}")
    seconds = float(match[1]) * {"s": 1, "m": 60, "h": 3600}[(match[2] or "s").lower()[0]]
    if not math.isfinite(seconds) or not 0 < seconds <= 604800:
        raise Refusal(f"duration must be positive and at most one week: {value!r}")
    return seconds


COMPARISONS = {"above", "below", "equals", "difference_below", "difference_above"}


def validate_condition(condition):
    if not isinstance(condition, dict):
        raise Refusal("condition must be a mapping")
    groups = [key for key in ("all", "any") if key in condition]
    if groups:
        if len(groups) != 1 or not isinstance(condition[groups[0]], list) or not condition[groups[0]]:
            raise Refusal("condition requires one nonempty all/any group")
        for child in condition[groups[0]]:
            validate_condition(child)
        return
    comparisons = COMPARISONS.intersection(condition)
    if len(comparisons) != 1:
        raise Refusal("condition requires exactly one comparison")
    op = next(iter(comparisons))
    if number(condition[op]) is None:
        raise Refusal(f"condition {op} requires a finite number")
    if op.startswith("difference_"):
        sensors = condition.get("sensors")
        if not isinstance(sensors, list) or len(sensors) != 2 or not all(isinstance(s, str) and s for s in sensors):
            raise Refusal("difference comparison requires two sensor names")
    elif not isinstance(condition.get("sensor"), str) or not condition["sensor"]:
        raise Refusal("comparison requires a sensor name")
    if op == "equals" and (number(condition.get("tolerance", 0)) is None or float(condition.get("tolerance", 0)) < 0):
        raise Refusal("equals tolerance must be finite and nonnegative")


def evaluate_condition(condition, readings):
    for group in ("all", "any"):
        if group in condition:
            results = [evaluate_condition(item, readings) for item in condition[group]]
            if group == "all":
                return "unreadable" if "unreadable" in results else "met" if all(r == "met" for r in results) else "not_met"
            return "met" if "met" in results else "unreadable" if all(r == "unreadable" for r in results) else "not_met"
    op = next(key for key in COMPARISONS if key in condition)
    sensors = condition["sensors"] if op.startswith("difference_") else [condition["sensor"]]
    values = [number(readings.get(sensor)) for sensor in sensors]
    if any(value is None for value in values):
        return "unreadable"
    value = abs(values[0] - values[1]) if len(values) == 2 else values[0]
    target = float(condition[op])
    met = (value > target if op in ("above", "difference_above") else
           value < target if op in ("below", "difference_below") else
           abs(value - target) <= float(condition.get("tolerance", 0)))
    return "met" if met else "not_met"


def first_met(condition, samples, dwell=None):
    required = parse_duration(dwell) if dwell is not None else 0.0
    since = None
    for timestamp, values in samples:
        if evaluate_condition(condition, values) != "met":
            since = None
        else:
            since = timestamp if since is None else since
            if timestamp - since >= required:
                return timestamp
    return None
