"""Reference client for the controller-mocker HTTP contract, for the emulator scheduler.

Drop this one file into the Emulator repo and build `MockerRigOutput` and `MockerTap`
on top of it. It owns the parts that are easy to get subtly wrong -- the role header,
the 4xx-vs-200-fault split, and the write-log cursor -- and nothing else. It does not
import, subclass or know about the scheduler's ports, so it stays a leaf dependency.

    pusher = MeasuredPusher("http://localhost:8090")
    pusher.push({"arctic.1.water_tank_temp": 41.5}, valid_for_s=9.0, row_index=412)

    tap = WriteTap("http://localhost:8090")
    result = tap.poll()
    if result.gap:
        ...                       # fail the current step, log result.gap_reason
    for entry in result.entries:  # delivered writes only
        ...

Standard library only, Python 3.7+, to match the mocker and the emulator Pi.
Contract: CONTRACT.md in the controller-mocker repo. Keys and actuator ids: contract/points.json.
"""

from __future__ import annotations

import json
import logging
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Mapping, NamedTuple, Optional, Sequence

CONTRACT = 1
DEFAULT_TIMEOUT_S = 5.0

log = logging.getLogger("mocker_client")


# -- errors ----------------------------------------------------------------------------
# Three failure modes, three types, because the caller must treat them differently.


class MockerError(Exception):
    """Base for every failure this module raises."""


class MockerUnavailable(MockerError):
    """The mocker could not be reached, or did not reply in time.

    Per decision 1, unreachable means unavailable -- never a fall back to hardware.
    The scheduler treats this as a rig failure.
    """


class MockerContractError(MockerError):
    """A 4xx: a wiring bug between programs. Never retry; fix the caller."""

    def __init__(self, status: int, error: str, detail: str, body: Mapping[str, Any]):
        super().__init__("{} {}: {}".format(status, error, detail))
        self.status = status
        self.error = error
        self.detail = detail
        self.body = dict(body)


class MockerRejected(MockerError):
    """One or more pushed keys were refused. A mapping bug: stop the run."""

    def __init__(self, rejected: Sequence[Mapping[str, str]], row_index: Optional[int]):
        super().__init__("mocker rejected {} key(s) on row {}: {}".format(
            len(rejected), row_index, rejected))
        self.rejected = [dict(r) for r in rejected]
        self.row_index = row_index


# -- transport --------------------------------------------------------------------------


class MockerClient:
    """One HTTP conversation with the mocker, as one role.

    Returns the decoded body for a 200. Raises MockerContractError for a 4xx/5xx and
    MockerUnavailable for a transport failure. A 200 carrying {"ok": false, "fault": ...}
    is returned as-is: a device fault is data, not an exception, and only the Controller side
    ever sees one on these routes.
    """

    def __init__(self, base_url: str, role: str, timeout_s: float = DEFAULT_TIMEOUT_S,
                 logger: Optional[logging.Logger] = None):
        self.base_url = base_url.rstrip("/")
        self.role = role
        self.timeout_s = timeout_s
        self.log = logger or log

    def request(self, method: str, path: str, body: Optional[Mapping[str, Any]] = None,
                query: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
        url = self.base_url + path
        if query:
            url += "?" + urllib.parse.urlencode({k: v for k, v in query.items() if v is not None})
        data = json.dumps(body).encode("utf-8") if body is not None else None

        request = urllib.request.Request(url, data=data, method=method)
        request.add_header("X-Mocker-Role", self.role)
        if data is not None:
            request.add_header("Content-Type", "application/json")

        try:
            with urllib.request.urlopen(request, timeout=self.timeout_s) as reply:
                return self._decode(reply.read(), reply.status, method, path)
        except urllib.error.HTTPError as exc:
            # 4xx and 5xx arrive here with a JSON envelope the mocker built.
            raw = exc.read()
            parsed = self._parse(raw)
            self.log.error("mocker contract error", extra={"fields": {
                "method": method, "path": path, "role": self.role, "status": exc.code,
                "error": parsed.get("error"), "detail": parsed.get("detail")}})
            raise MockerContractError(exc.code, str(parsed.get("error", "unknown")),
                                      str(parsed.get("detail", "")), parsed)
        except (urllib.error.URLError, OSError) as exc:
            self.log.error("mocker unreachable", extra={"fields": {
                "method": method, "path": path, "url": self.base_url, "reason": str(exc)}})
            raise MockerUnavailable("{} {} failed: {}".format(method, url, exc))

    @staticmethod
    def _parse(raw: bytes) -> Dict[str, Any]:
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return {}
        return parsed if isinstance(parsed, dict) else {}

    def _decode(self, raw: bytes, status: int, method: str, path: str) -> Dict[str, Any]:
        parsed = self._parse(raw)
        if not parsed:
            raise MockerContractError(status, "bad-reply", "not a JSON object", {})
        if parsed.get("ok") is not True and not (self.role == "controller" and "fault" in parsed):
            raise MockerContractError(status, "bad-reply", "success envelope is missing or false", parsed)
        return parsed

    def health(self) -> Dict[str, Any]:
        """GET /v1/health. Call before arming; check contract and families."""
        return self.request("GET", "/v1/health")

    def state(self) -> Dict[str, Any]:
        """GET /v1/state. Every point the mocker holds, with its own view of validity.

        Added in the Emulator copy; it is not in the controller-mocker reference client. The
        operator surface needs the mocker's own answer -- `unreadable`, `expires_in_s`,
        `last_writer` -- because the scheduler's record only shows what it pushed, which
        is not evidence that the mocker still holds it. Read-only and cursor-free: this
        route does not touch the write log, so polling it cannot perturb a replay.
        """
        return self.request("GET", "/v1/state")

    def check_ready(self, expect_families: Sequence[str]) -> Dict[str, Any]:
        """Health check with the two assertions worth making before a run.

        Raises MockerContractError if the contract version differs or a family the
        adapter intends to push is not served -- both are configuration drift that
        would otherwise show up as rejected keys halfway through a run.
        """
        reply = self.health()
        if reply.get("contract") != CONTRACT:
            raise MockerContractError(409, "contract", "mocker speaks contract {}, client speaks {}".format(
                reply.get("contract"), CONTRACT), reply)
        served = set(reply.get("families") or ())
        missing = [f for f in expect_families if f not in served]
        if missing:
            raise MockerContractError(409, "family-disabled",
                                      "not served: {} (MOCKER_FAMILIES={})".format(missing, sorted(served)),
                                      reply)
        self.log.info("mocker ready", extra={"fields": {
            "boot_id": reply.get("boot_id"), "families": sorted(served), "run": reply.get("run")}})
        return reply


# -- pushing measured values --------------------------------------------------------------


class MeasuredPusher:
    """PUT /v1/measured, one call per CSV row. Role: emulator."""

    def __init__(self, base_url: str, timeout_s: float = DEFAULT_TIMEOUT_S,
                 logger: Optional[logging.Logger] = None):
        self.client = MockerClient(base_url, "emulator", timeout_s, logger)
        self.log = logger or log

    def push(self, values: Mapping[str, Any], valid_for_s: float,
             row_index: Optional[int] = None) -> Dict[str, Any]:
        """Push one row's measured values.

        Omit a key for a blank cell; never send 0 or a default for a missing reading.
        Raises MockerRejected if any key was refused -- that is a mapping bug, and the
        run must stop rather than continue against a half-applied row.
        """
        if not values:
            # Nothing to say about this row. A push with an empty body is a 400.
            self.log.debug("empty row, nothing pushed", extra={"fields": {"row_index": row_index}})
            return {"ok": True, "row_index": row_index, "applied": [], "rejected": []}

        reply = self.client.request("PUT", "/v1/measured", {
            "row_index": row_index, "valid_for_s": valid_for_s, "values": dict(values)})

        rejected = reply.get("rejected") or []
        if rejected:
            self.log.error("mocker rejected pushed keys", extra={"fields": {
                "row_index": row_index, "rejected": rejected}})
            raise MockerRejected(rejected, row_index)
        if set(reply.get("applied") or []) != set(values):
            raise MockerContractError(200, "bad-reply", "measured reply did not acknowledge every supplied key", reply)
        return reply


# -- reading the write log ------------------------------------------------------------------


class PollResult(NamedTuple):
    entries: List[Dict[str, Any]]   # delivered writes only; empty when gap is True
    gap: bool                       # True: the tap cannot prove what happened. Fail the step.
    gap_reason: Optional[str]
    boot_id: str
    undelivered: List[Dict[str, Any]]   # faults and refusals: log, never match


class WriteTap:
    """GET /v1/writes with the cursor handled. Role: emulator.

    Keeps `since` (the last seq seen) and `boot_id`. The first poll sends since=0
    and omits boot_id; every later poll sends both.

    On a gap this returns no entries at all and resynchronises the cursor past the
    unprovable window. The caller must fail the current step: a gap means the evidence
    for it is missing, and a missing proof is not a pass.
    """

    def __init__(self, base_url: str, timeout_s: float = DEFAULT_TIMEOUT_S,
                 logger: Optional[logging.Logger] = None):
        self.client = MockerClient(base_url, "emulator", timeout_s, logger)
        self.log = logger or log
        self.since = 0
        self.boot_id: Optional[str] = None

    def poll(self) -> PollResult:
        reply = self.client.request("GET", "/v1/writes",
                                    query={"since": self.since, "boot_id": self.boot_id})
        boot_id = str(reply.get("boot_id"))
        writes = reply.get("writes") or []
        if not isinstance(writes, list) or any(not isinstance(e, dict) or type(e.get("delivered")) is not bool for e in writes):
            raise MockerContractError(200, "bad-reply", "invalid writes/delivered fields", reply)
        if self.boot_id is not None and boot_id != self.boot_id and not reply.get("gap"):
            raise MockerContractError(200, "bad-reply", "boot identity changed without a gap", reply)
        if not reply.get("gap"):
            previous = self.since
            for entry in writes:
                seq = entry.get("seq")
                if type(seq) is not int or seq <= previous:
                    raise MockerContractError(200, "bad-reply", "write sequence did not increase", reply)
                previous = seq

        if reply.get("gap"):
            reason = reply.get("gap_reason") or "unknown"
            # Resync past the window we cannot account for, so the gap is reported once.
            self.since = max(int(reply.get("next_seq", 1)) - 1, 0)
            self.boot_id = boot_id
            self.log.error("write log gap", extra={"fields": {
                "reason": reason, "oldest_seq": reply.get("oldest_seq"),
                "next_seq": reply.get("next_seq"), "resync_since": self.since}})
            return PollResult([], True, reason, boot_id, [])

        if self.boot_id is None:
            self.boot_id = boot_id

        if writes:
            # Advance to the last seq seen -- never to next_seq, which would skip an entry.
            self.since = max(int(entry["seq"]) for entry in writes)

        delivered = [e for e in writes if e.get("delivered")]
        undelivered = [e for e in writes if not e.get("delivered")]
        for entry in undelivered:
            self.log.warning("undelivered write", extra={"fields": {
                "seq": entry.get("seq"), "key": entry.get("key"), "fault": entry.get("fault")}})
        return PollResult(delivered, False, None, boot_id, undelivered)


# -- run control ------------------------------------------------------------------------------


class RunControl:
    """Run boundaries and fault cleanup. Role: test (not emulator)."""

    def __init__(self, base_url: str, timeout_s: float = DEFAULT_TIMEOUT_S,
                 logger: Optional[logging.Logger] = None):
        self.client = MockerClient(base_url, "test", timeout_s, logger)
        self.log = logger or log

    def clear_faults(self) -> int:
        return int(self.client.request("DELETE", "/v1/faults").get("cleared", 0))

    def reset(self, commands=None) -> Dict[str, Any]:
        """Reset points, optionally seeding command starting values without write-log events. Refused during a run.

        Does NOT clear the write log: seq and boot_id continue across a reset.
        """
        return self.client.request("POST", "/v1/reset", {} if commands is None else {"commands": commands})

    def start(self, run_id: str) -> Dict[str, Any]:
        reply = self.client.request("POST", "/v1/run/start", {"run_id": run_id})
        self.log.info("mocker run started", extra={"fields": {"run_id": run_id}})
        return reply

    def end(self, run_id: str) -> Dict[str, Any]:
        reply = self.client.request("POST", "/v1/run/end", {"run_id": run_id})
        self.log.info("mocker run ended", extra={"fields": {"run_id": run_id}})
        return reply

    def end_quietly(self, run_id: str) -> None:
        """For teardown after a crash: a stale run blocks the next reset."""
        try:
            self.end(run_id)
        except MockerError as exc:
            self.log.warning("could not end run", extra={"fields": {"run_id": run_id, "reason": str(exc)}})


# -- write log entry -> actuator ------------------------------------------------------------
# The ids below are the ones already in the emulator's column_map, from
# Actuator-Column-Map.csv. See docs/EMULATOR_WRITELOG.md for the full table and for the
# two unresolved items (arctic.mode code-to-text, and the arctic setpoint tolerance).

# Register 2001 code -> the step text the registry compares, from
# ArcticHPSensor.WORKING_MODE_MAP. The write log carries the code; steps carry the text.
ARCTIC_WORKING_MODES = {0: "Cooling Mode", 1: "Floor Heating Mode",
                        2: "Fan Coil Heating Mode", 5: "Hot Water Mode"}

# Register 2000 code -> step text, from ArcticHPSensor.UNIT_ON_OFF_MAP.
ARCTIC_UNIT_ON_OFF = {0: "Off", 1: "On"}

ACTUATOR_IDS = {
    ("arctic", "unit_onoff"): "arctic.power",
    ("arctic", "working_mode"): "arctic.mode",
    ("arctic", "cooling_setpoint"): "arctic.setpoint.cooling",
    ("arctic", "hot_water_setpoint"): "arctic.setpoint.hot_water",
    ("arctic", "esp32_mode"): "arctic.temp_source",
    ("climate_master", "mc_switch"): "cm.mode",
    ("climate_master", "emergency_shutdown"): "cm.power",
    ("climate_master", "cl_setpoint_command"): "cm.setpoint.cooling",
    ("climate_master", "ht_setpoint_command"): "cm.setpoint.heating",
    ("climate_master", "cld"): "cm.deadband.cld",
    ("climate_master", "htd"): "cm.deadband.htd",
    ("climate_master", "cc_mode"): "cm.binary.cc_mode",
    ("climate_master", "hc_mode"): "cm.binary.hc_mode",
}

# Writes that are real Controller traffic with no actuator behind them. Log, never match.
NOT_ACTUATORS = {
    ("climate_master", "test_mode"), ("climate_master", "rv_manual"),
    ("climate_master", "c1_manual"), ("climate_master", "c2_manual"),
    ("climate_master", "system_reset"), ("climate_master", "fault_count_reset"),
    ("climate_master", "pulse_signal_value"),
    ("cm_circulation", "source_pump"), ("cm_circulation", "load_pump"),
}


def step_value_for(entry: Mapping[str, Any]) -> Any:
    """The write log's `value` in the step's own vocabulary.

    Only the three Arctic enums need translating; everything else is already in the
    units the registry compares. Arctic setpoints come back as whole degC -- see
    docs/EMULATOR_WRITELOG.md 5(b) before comparing one against a fractional step.
    """
    pair = (entry.get("family"), entry.get("point"))
    value = entry.get("value")
    if pair == ("arctic", "working_mode") and value is not None:
        return ARCTIC_WORKING_MODES.get(int(value))
    if pair == ("arctic", "unit_onoff") and value is not None:
        return ARCTIC_UNIT_ON_OFF[1 if value else 0]
    if pair == ("climate_master", "mc_switch") and value is not None:
        return "Cooling" if value else "Heating"
    if pair == ("climate_master", "emergency_shutdown") and value is not None:
        return "shutdown" if value else "startup"      # inverted, on purpose
    return value


def actuator_for(entry: Mapping[str, Any]) -> Optional[str]:
    """The column_map actuator id for a write log entry, or None if it is not a step.

    None covers both the known non-actuators above and anything unrecognised; an
    unrecognised pair is logged at WARNING because it means this table has drifted
    from the mocker's device tables.
    """
    pair = (entry.get("family"), entry.get("point"))
    if pair in ACTUATOR_IDS:
        return ACTUATOR_IDS[pair]
    if pair not in NOT_ACTUATORS:
        log.warning("write for an unknown point", extra={"fields": {
            "family": pair[0], "point": pair[1], "seq": entry.get("seq")}})
    return None
