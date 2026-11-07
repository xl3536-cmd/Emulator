"""Pure, source-time mapping. Every refusal names the step and recorded evidence."""
from .column_map import expected_write, normalize, value_matches
from .conditions import evaluate_condition, parse_duration
from .config import Settings
from .model import Refusal, Segment, StepMap


def build_step_map(test, timeline, settings=None, pump_prefixes=None):
    settings = settings or Settings()
    steps = test.steps
    rows = timeline.rows
    cursor, segments, warnings = 0, [], []
    actions = [expected_write(step, pump_prefixes) for step in steps if step["kind"] == "action"]
    for action in actions:
        if action.column not in timeline.header:
            raise Refusal(f"{action.actuator} {dict(action.target)}: missing CSV column {action.column}")
    for index, step in enumerate(steps):
        kind = step["kind"]
        hold = max(0, min(cursor - 1, len(rows) - 1))
        try:
            if kind == "action":
                expect = expected_write(step, pump_prefixes)
                change = next((r.index for r in rows[cursor:] if value_matches(expect, r.values.get(expect.column))), None)
                if change is None:
                    raise Refusal(f"no row >= {cursor} matches {expect.column}={expect.value!r}")
                lead_in = change - cursor
                if lead_in > settings.lead_in_warn_rows:
                    warnings.append(f"step {index}: skips {lead_in} lead-in rows before row {change}")
                hold = max(0, change - 1)
                segments.append(Segment(index, kind, None, None, hold, lead_in, expect,
                                        f"first {expect.column}={expect.value!r} at row {change}"))
                cursor = change
            elif kind == "note":
                segments.append(Segment(index, kind, None, None, hold, found_by="note; no data consumed"))
            elif kind == "wait":
                duration = parse_duration(step["duration"])
                count = round(duration / timeline.interval_s)
                if count < 1:
                    raise Refusal("wait rounds to zero recorded rows")
                end = cursor + count - 1
                if end >= len(rows):
                    raise Refusal(f"CSV too short: needs rows {cursor}–{end}; last row is {len(rows)-1}")
                for action in actions:
                    initial = normalize(action.actuator, rows[cursor].values.get(action.column))
                    for row in rows[cursor + 1:end + 1]:
                        value = normalize(action.actuator, row.values.get(action.column))
                        different = (abs(value - initial) > action.tolerance if type(value) in (int, float) and type(initial) in (int, float)
                                     else value != initial)
                        if different:
                            raise Refusal(f"actuator column {action.column} changes inside wait at row {row.index}: {initial!r} → {value!r}")
                segments.append(Segment(index, kind, cursor, end, end, found_by=f"round({duration:g}s / {timeline.interval_s:g}s) = {count} rows"))
                cursor = end + 1
            else:
                dwell = parse_duration(step["dwell"]) if step.get("dwell") is not None else 0
                since, end = None, None
                for row in rows[cursor:]:
                    if evaluate_condition(step, row.values) != "met":
                        since = None
                    else:
                        since = row.t if since is None else since
                        if row.t - since >= dwell:
                            end = row.index
                            break
                if end is None:
                    raise Refusal("condition never held for its dwell in this CSV")
                segments.append(Segment(index, kind, cursor, end, end, found_by=f"continuously met from data t={since:g}s for >= {dwell:g}s"))
                cursor = end + 1
        except Refusal as exc:
            raise Refusal(f"step {index} ({kind}): {exc}") from exc
    if any(segment.kind in ("action", "note") and segment.hold_row == 0 for segment in segments[:1]):
        warnings.append("Initial zero-row steps hold row 0; no pre-recording row exists.")
    if cursor < len(rows):
        warnings.append(f"Tail rows {cursor}–{len(rows)-1} are never played.")
    return StepMap(tuple(segments), tuple(warnings))
