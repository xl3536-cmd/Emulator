from dataclasses import dataclass
from typing import Any, Mapping, Optional


class Refusal(ValueError):
    """An input cannot be replayed truthfully; contains an operator-facing reason."""


@dataclass(frozen=True)
class Row:
    index: int
    t: float
    timestamp: str
    values: Mapping[str, Any]


@dataclass(frozen=True)
class Timeline:
    header: tuple[str, ...]
    rows: tuple[Row, ...]
    interval_s: float


@dataclass(frozen=True)
class ExpectedWrite:
    actuator: str
    target: Mapping[str, Any]
    value: Any
    column: str
    tolerance: float = 0.0


@dataclass(frozen=True)
class Segment:
    step: int
    kind: str
    first_row: Optional[int]
    last_row: Optional[int]
    hold_row: int
    lead_in_rows: int = 0
    expect: Optional[ExpectedWrite] = None
    found_by: str = ""


@dataclass(frozen=True)
class StepMap:
    segments: tuple[Segment, ...]
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class TapEvent:
    actuator: str
    target: Mapping[str, Any]
    value: Any
    seen_at: float
    source: str
    run_id: Optional[str] = None


@dataclass(frozen=True)
class FeedEvent:
    seq: int
    at: float
    kind: str
    step: Optional[int]
    extra: str
    extra_fields: tuple[str, ...] = ()


@dataclass(frozen=True)
class FeedPage:
    run_id: Optional[str]
    state: str
    step: Optional[int]
    done: Optional[int]
    seq: int
    events: tuple[FeedEvent, ...]
