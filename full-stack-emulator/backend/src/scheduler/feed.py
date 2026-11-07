import json
import math
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from .model import FeedEvent, FeedPage, Refusal


class FeedUnavailable(Exception):
    def __init__(self, reason, reset_cursor=False):
        super().__init__(reason)
        self.reset_cursor = reset_cursor


def _index(text):
    if text == "-":
        return None
    value = int(text)
    if value < 0:
        raise ValueError("negative index")
    return value


def parse_page(text):
    lines = text.splitlines()
    if not lines or lines[0] != "CONTROLLERSYNC\t1":
        raise Refusal(f"feed version: {lines[0] if lines else 'empty response'}")
    try:
        separator = lines.index("---")
        headers = {}
        for line in lines[1:separator]:
            fields = line.split("\t")
            if fields[0] in headers:
                raise ValueError("duplicate header")
            headers[fields[0]] = fields[1:]
        run_fields = headers["RUN"]
        if len(run_fields) < 2:
            raise ValueError("RUN header requires a run ID and state")
        # Version 1 controllers may append metadata (currently a '-' field).
        # Run identity and lifecycle remain the first two fields.
        run, state = run_fields[:2]
        step, _kind = headers["STEP"]
        done, = headers["DONE"]
        seq, = headers["SEQ"]
        seq = int(seq)
        if seq < 0 or state not in ("idle", "running", "finished", "halted", "aborted", "leak", "unknown"):
            raise ValueError("invalid run state or sequence")
        events, previous = [], -1
        for line in lines[separator + 1:]:
            fields = line.split("\t")
            if len(fields) < 5:
                raise ValueError(f"malformed body line {line!r}")
            event_seq, at = int(fields[0]), float(fields[1])
            if not math.isfinite(at) or event_seq <= previous or event_seq > seq:
                raise ValueError(f"invalid event sequence/time in {line!r}")
            step_index = _index(fields[3])
            if fields[2] in ("STEP_START", "STEP_DONE", "STEP_SKIP", "STEP_FAIL", "ACTION_SENT") and step_index is None:
                raise ValueError(f"step index required in {line!r}")
            events.append(FeedEvent(event_seq, at, fields[2], step_index, fields[4], tuple(fields[5:])))
            previous = event_seq
        return FeedPage(None if run == "-" else run, state, _index(step), _index(done), seq, tuple(events))
    except (ValueError, KeyError, TypeError) as exc:
        raise Refusal(f"malformed feed: {exc}; response={text!r}") from exc


class FeedSource:
    def __init__(self, settings):
        self.settings = settings

    def _get(self, path):
        url = self.settings.base_url + path
        try:
            with urlopen(Request(url, headers={"Accept": "text/plain, application/json"}), timeout=self.settings.feed_timeout_s) as response:
                return response.read(8 * 1024 * 1024).decode("utf-8")
        except HTTPError as exc:
            reason = exc.read(4096).decode("utf-8", errors="replace")
            # 400 is a malformed `since`; 409 is a well-formed one that belongs
            # to an older run, which happens whenever Controller starts a shorter run
            # than the last. Both mean the cursor is worthless, and holding on
            # to it wedges the poll loop for good -- the emulator would never
            # see the new run at all. Controller's DATA_SCHEDULER_PLAN says to reset
            # and re-poll with `run`.
            raise FeedUnavailable(f"GET {url}: HTTP {exc.code} {reason}",
                                  reset_cursor=exc.code in (400, 409)) from exc
        except (URLError, OSError) as exc:
            raise FeedUnavailable(f"GET {url}: {exc}") from exc

    def poll(self, since=None, run=None):
        """One feed page. `run` is the run our `since` belongs to, not a filter.

        Sending it is what lets Controller tell a stale bookmark from a bad one: when
        the run has changed under us it ignores `since` and replays the new run
        from the top, instead of refusing a cursor that cannot belong to it.
        Without it the first poll after a shorter run 409s forever.
        """
        parameters = []
        if since is not None:
            parameters.append(f"since={since}")
        if run:
            parameters.append(f"run={quote(str(run), safe='')}")
        query = ("?" + "&".join(parameters)) if parameters else ""
        return parse_page(self._get("/api/automation/runs/sync" + query))

    def procedure(self, run_id):
        raw = self._get(f"/api/automation/runs/{quote(run_id, safe='')}/procedure")
        try:
            reply = json.loads(raw)
            if reply.get("run_id") != run_id or not isinstance(reply.get("yaml"), str):
                raise ValueError("wrong run_id or missing YAML")
            return reply["yaml"]
        except (ValueError, AttributeError) as exc:
            raise Refusal(f"procedure {run_id}: {exc}") from exc
