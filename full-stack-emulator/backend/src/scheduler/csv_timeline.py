import csv
from datetime import datetime
import io

from .config import Settings
from .model import Refusal, Row, Timeline


def load_timeline(text, settings=None):
    settings = settings or Settings()
    reader = csv.reader(io.StringIO(text.lstrip("\ufeff")), strict=True)
    try:
        header = tuple(next(reader))
        if not header or any(not h.strip() for h in header) or len({h.casefold() for h in header}) != len(header):
            raise Refusal("CSV requires unique, nonempty column names")
        time_col = next((h for h in header if h.casefold() == settings.time_column.casefold()), None)
        if not time_col:
            raise Refusal(f"CSV timestamp column {settings.time_column!r} is missing")
        rows = []
        first = previous = None
        for cells in reader:
            if not cells:
                continue
            line = reader.line_num
            if len(cells) != len(header):
                raise Refusal(f"CSV line {line}: expected {len(header)} cells, got {len(cells)}")
            values = {key: cell.strip() if cell.strip() not in ("", "--") else None for key, cell in zip(header, cells)}
            raw = values[time_col]
            try:
                stamp = datetime.fromisoformat((raw or "").replace("Z", "+00:00"))
                first = stamp if first is None else first
                seconds = (stamp - first).total_seconds()
            except (ValueError, TypeError) as exc:
                raise Refusal(f"CSV line {line}: invalid timestamp {raw!r}: {exc}") from exc
            if previous is not None:
                gap = seconds - previous
                if abs(gap - settings.row_interval_s) > settings.row_tolerance_s:
                    raise Refusal(f"CSV row {len(rows)} (line {line}): gap {gap:g}s; expected {settings.row_interval_s:g} ± {settings.row_tolerance_s:g}s")
            rows.append(Row(len(rows), seconds, raw, values))
            previous = seconds
        if not rows:
            raise Refusal("CSV contains no data rows")
        return Timeline(header, tuple(rows), settings.row_interval_s)
    except (csv.Error, StopIteration) as exc:
        raise Refusal(f"invalid or empty CSV: {exc}") from exc
