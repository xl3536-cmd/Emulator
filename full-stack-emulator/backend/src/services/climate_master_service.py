"""Read-only operator view of the ClimateMaster side of the controller-mocker.

Why this exists
---------------
The scheduler already knows what it *pushed* and what its write tap *observed*.
Neither is evidence that the mocker currently holds anything: a push that has aged
past its `valid_for_s` reads `no_response "expired"` on Controller's side while the
emulator's own record still shows the last number it sent. This service asks the
mocker instead, via `GET /v1/state`, and reports the mocker's own `unreadable`,
`expires_in_s` and `last_writer` for every ClimateMaster point.

What it deliberately does not do
--------------------------------
It never writes. No push, no run control, no fault injection. The emulator must not
be able to manufacture write-log traffic, because the write log is the only evidence
a wire check has; a surface that could forge an entry would make every ClimateMaster
step pass for the wrong reason. `GET /v1/state` and `GET /v1/health` are both
cursor-free, so polling this route cannot perturb a replay in progress.

Shape of the reply
------------------
The point inventory comes from the bundled contract catalog, not from the live
reply, so the page renders the full ClimateMaster surface even when the mocker is
unreachable -- including the 24 measured points that have no recording column and
will therefore stay dark for the whole run. `replayable` in the catalog is exactly
that distinction; it is not re-derived here.
"""
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from src.scheduler.mocker_client import (
    ACTUATOR_IDS,
    CONTRACT,
    MockerClient,
    MockerError,
    MockerUnavailable,
    step_value_for,
)
from src.scheduler.rig import CATALOG
from src.utils.logging import get_logger

logger = get_logger(__name__)

CM_FAMILY = "climate_master"
CIRCULATION_FAMILY = "cm_circulation"
FAMILIES = (CM_FAMILY, CIRCULATION_FAMILY)

# Point classes as the mocker reports them, in the order the page shows them.
CLASS_GROUPS = (("measured", "measured"), ("command", "commands"), ("echo", "echoes"))


def _catalog_points() -> Dict[int, Dict[str, List[Dict[str, Any]]]]:
    """Static ClimateMaster inventory, grouped device -> group -> points.

    Built once at import. Every field here comes from the bundled contract; nothing
    about which points exist or which are replayable is maintained by hand.
    """
    devices: Dict[int, Dict[str, List[Dict[str, Any]]]] = {}
    for point in CATALOG["points"]:
        family = point["family"]
        if family not in FAMILIES:
            continue
        device_id = point["device_id"]
        groups = devices.setdefault(device_id, {name: [] for _, name in CLASS_GROUPS})
        groups.setdefault("circulation", [])
        entry = {
            "key": point["key"],
            "family": family,
            "point": point["name"],
            "class": point["class"],
            "type": point["type"],
            "unit": point.get("unit"),
            "csv_column": point.get("csv_column"),
            # replayable == the emulator has a recorded column to push from.
            # A measured point that is not replayable stays dark all run.
            "replayable": bool(point.get("replayable")),
            "address": point.get("address"),
            "actuator": ACTUATOR_IDS.get((family, point["name"])),
        }
        if family == CIRCULATION_FAMILY:
            groups["circulation"].append(entry)
        else:
            groups[dict(CLASS_GROUPS)[point["class"]]].append(entry)
    for groups in devices.values():
        for points in groups.values():
            points.sort(key=lambda item: item["point"])
    return devices


CM_CATALOG = _catalog_points()


class ClimateMasterService:
    """One read of the mocker per request. No cached live values, by design.

    A cached reading of an expiring point is the exact failure the page exists to
    prevent, so nothing live is memoised; only the transport object is reused.
    """

    def __init__(self):
        self._client: Optional[MockerClient] = None
        self._client_url: Optional[str] = None

    @staticmethod
    def _manager():
        """Imported here, not at module scope, so the view logic stays importable.

        A module-level import of emulator_manager constructs every hardware manager
        as a side effect; deferring it keeps this module a leaf that tests can load
        without a rig, FastAPI or pydantic present.
        """
        from src.managers.emulator_manager import emulator_manager
        return emulator_manager.sync_scheduling_manager

    @property
    def settings(self):
        return self._manager().settings

    def _client_for(self, url: str, timeout_s: float) -> MockerClient:
        if self._client is None or self._client_url != url:
            self._client = MockerClient(url, "emulator", timeout_s, logger)
            self._client_url = url
        return self._client

    def mocker_view(self) -> Dict[str, Any]:
        settings = self.settings
        url = settings.mocker_url
        families = list(settings.mocker_families)
        reply: Dict[str, Any] = {
            "url": url,
            "fetched_at": datetime.now(timezone.utc).isoformat(),
            "reachable": False,
            "error": None,
            "expected_families": families,
            "served_families": [],
            "climate_master_served": CM_FAMILY in families,
            "circulation_served": CIRCULATION_FAMILY in families,
            "contract": None,
            "contract_expected": CONTRACT,
            "contract_ok": False,
            "boot_id": None,
            "run": None,
        }

        live: Dict[str, Dict[str, Any]] = {}
        if not reply["climate_master_served"] and not reply["circulation_served"]:
            # Neither family is assigned to the mocker, so there is nothing to read.
            # Render the catalog with no live values rather than calling at all.
            reply["error"] = (
                "Neither climate_master nor cm_circulation is in MOCKER_FAMILIES "
                "({}); the emulator is not pushing or tapping ClimateMaster.".format(
                    ",".join(families) or "empty")
            )
        else:
            try:
                client = self._client_for(url, settings.feed_timeout_s)
                health = client.health()
                reply["reachable"] = True
                reply["contract"] = health.get("contract")
                reply["contract_ok"] = health.get("contract") == CONTRACT
                reply["boot_id"] = health.get("boot_id")
                reply["run"] = health.get("run")
                reply["served_families"] = sorted(health.get("families") or ())
                missing = [f for f in families if f not in reply["served_families"]]
                if missing:
                    reply["error"] = "mocker does not serve {}".format(", ".join(missing))
                state = client.state()
                reply["boot_id"] = state.get("boot_id", reply["boot_id"])
                # /v1/state carries every family the mocker serves. Keep only the
                # ClimateMaster keys, or `counts.live` silently counts Arctic points.
                known = {point["key"] for groups in CM_CATALOG.values()
                         for points in groups.values() for point in points}
                for point in state.get("points") or ():
                    if isinstance(point, dict) and point.get("key") in known:
                        live[point["key"]] = point
            except MockerUnavailable as exc:
                reply["error"] = "mocker unreachable at {}: {}".format(url, exc)
                logger.warning("ClimateMaster view: mocker unreachable at %s: %s", url, exc)
            except MockerError as exc:
                # A contract error still tells the operator something true about the
                # far end, so it is reported rather than raised into a 500.
                reply["reachable"] = True
                reply["error"] = str(exc)
                logger.warning("ClimateMaster view: mocker contract error: %s", exc)

        observed = self._manager().snapshot().get("mocker_commands") or {}
        reply["devices"] = [
            self._device_view(device_id, CM_CATALOG[device_id], live, observed)
            for device_id in sorted(CM_CATALOG)
        ]
        reply["counts"] = {
            "points": sum(len(points) for groups in CM_CATALOG.values() for points in groups.values()),
            "replayable": sum(1 for groups in CM_CATALOG.values() for points in groups.values()
                              for point in points if point["replayable"]),
            "dark": sum(1 for groups in CM_CATALOG.values() for point in groups["measured"]
                        if not point["replayable"]),
            "live": len(live),
        }
        return reply

    def _device_view(self, device_id: int, groups: Dict[str, List[Dict[str, Any]]],
                     live: Dict[str, Dict[str, Any]], observed: Dict[str, Any]) -> Dict[str, Any]:
        view: Dict[str, Any] = {"device_id": device_id}
        for name, points in groups.items():
            view[name] = [self._point_view(point, live.get(point["key"]), observed.get(point["key"]))
                          for point in points]
        return view

    @staticmethod
    def _point_view(point: Dict[str, Any], live: Optional[Dict[str, Any]],
                    observed: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        entry = dict(point)
        entry["live"] = live is not None
        value = live.get("value") if live else None
        # `unreadable` on the wire is the mocker's NoValue *reason*, not a flag:
        # "never set", "never written", "expired", or null when the point reads.
        # The reason is the useful half -- "expired" on a replayed point means the
        # scheduler stalled, while "never set" on a dark point is just the truth --
        # so it is carried through rather than collapsed to a boolean.
        reason = live.get("unreadable") if live else None
        entry["unreadable"] = bool(reason) if live else None
        entry["unreadable_reason"] = reason if isinstance(reason, str) else None
        # The verdict outranks any value sent alongside it. When the mocker says
        # nothing at all the point is unknown rather than readable -- never filled
        # with a default, which is the one failure mode that makes a replay lie.
        entry["value"] = None if entry["unreadable"] else value
        entry["display_value"] = (
            None if entry["value"] is None
            else step_value_for({"family": point["family"], "point": point["point"], "value": value})
        )
        entry["expires_in_s"] = live.get("expires_in_s") if live else None
        entry["last_writer"] = live.get("last_writer") if live else None
        entry["last_write_age_s"] = live.get("last_write_age_s") if live else None
        # What this run's write tap saw, where it saw anything. Distinct from the
        # value above: that is what the mocker holds now, this is what Controller sent.
        entry["observed_write"] = dict(observed) if observed else None
        return entry


climate_master_service = ClimateMasterService()
