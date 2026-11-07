"""ClimateMaster mocker view. No app singleton, sockets, subprocesses or Pi.

The service is deliberately importable without FastAPI, pydantic or a rig: it
defers the emulator_manager import, so these run anywhere the scheduler tests do.

One honest limitation, repeated in DESIGN.md: there is no `/v1/state` example in
the bundled contract set, so the fixtures below are hand-built from the mocker's
own `PointStore.snapshot` (controller-mocker `mocker/state.py`) rather than replayed from
a captured exchange. The ten routes that do have examples stay covered by
tests/test_scheduling.py.
"""
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.scheduler.mocker_client import MockerContractError, MockerUnavailable
from src.services.climate_master_service import CM_CATALOG, ClimateMasterService

CATALOG = json.loads((Path(__file__).resolve().parents[1] /
                      "src/scheduler/contracts/mocker-points.json").read_text(encoding="utf-8"))

FAMILIES = ("arctic", "climate_master", "cm_circulation")
HEALTH = {"ok": True, "contract": 1, "boot_id": "a1b2c3d4",
          "families": list(FAMILIES), "run": {"run_id": "run-42"}}


def state(points):
    return {"ok": True, "run": {"run_id": "run-42"}, "boot_id": "a1b2c3d4", "points": points}


def measured(key, value, unreadable=None, expires_in_s=None):
    """One PointStore.snapshot row. `unreadable` is a reason string or None."""
    return {"key": key, "class": "measured", "type": "analog", "value": value,
            "unreadable": unreadable, "expires_in_s": expires_in_s,
            "last_writer": "emulator", "last_write_age_s": 1.9}


class FakeClient:
    def __init__(self, health=None, state_reply=None, raises=None):
        self._health = health if health is not None else HEALTH
        self._state = state_reply if state_reply is not None else state([])
        self._raises = raises

    def health(self):
        if self._raises:
            raise self._raises
        return self._health

    def state(self):
        return self._state


def service(client, families=FAMILIES, commands=None):
    instance = ClimateMasterService()
    settings = SimpleNamespace(mocker_url="http://mocker:8090", mocker_families=tuple(families),
                               feed_timeout_s=2.0)
    manager = SimpleNamespace(settings=settings,
                              snapshot=lambda: {"mocker_commands": dict(commands or {})})
    instance._manager = staticmethod(lambda: manager)
    instance._client_for = lambda url, timeout: client
    return instance


class CatalogTests(unittest.TestCase):
    def test_inventory_matches_the_bundled_contract_for_both_units(self):
        self.assertEqual(sorted(CM_CATALOG), [1, 2])
        for device_id, groups in CM_CATALOG.items():
            with self.subTest(device=device_id):
                self.assertEqual(len(groups["measured"]), 26)
                self.assertEqual(len(groups["commands"]), 15)
                self.assertEqual(len(groups["echoes"]), 2)
                self.assertEqual(len(groups["circulation"]), 2)

    def test_exactly_two_measured_points_per_unit_have_a_recording_column(self):
        # The honest size of a ClimateMaster replay: two temperatures reach Controller's
        # screen, and 24 alarms, counters and compressor statuses stay dark.
        for device_id, groups in CM_CATALOG.items():
            replayed = [p for p in groups["measured"] if p["replayable"]]
            dark = [p for p in groups["measured"] if not p["replayable"]]
            with self.subTest(device=device_id):
                self.assertEqual(sorted(p["point"] for p in replayed), ["lwt_load", "lwt_source"])
                self.assertEqual(len(dark), 24)
                self.assertTrue(all(p["csv_column"] is None for p in dark))

    def test_the_eight_actuators_are_present_and_nothing_else_claims_one(self):
        actuators = sorted(p["actuator"] for groups in CM_CATALOG.values()
                           for p in groups["commands"] if p["actuator"])
        self.assertEqual(actuators, sorted([
            "cm.binary.cc_mode", "cm.binary.hc_mode", "cm.deadband.cld", "cm.deadband.htd",
            "cm.mode", "cm.power", "cm.setpoint.cooling", "cm.setpoint.heating"] * 2))
        # Low Temp loop traffic, resets and the pulse signal are real Controller writes
        # with no actuator behind them; emitting one produces a phantom step.
        for name in ("test_mode", "rv_manual", "c1_manual", "c2_manual",
                     "system_reset", "fault_count_reset", "pulse_signal_value"):
            point = next(p for p in CM_CATALOG[1]["commands"] if p["point"] == name)
            self.assertIsNone(point["actuator"], name)
        for point in CM_CATALOG[1]["circulation"]:
            self.assertIsNone(point["actuator"], point["key"])

    def test_the_sixteen_command_and_echo_columns_are_not_marked_replayable(self):
        # These have a CSV column, which is what makes them look pushable. During a
        # replay the column is a readback of the original run and Controller owns the point.
        with_column = [p for groups in CM_CATALOG.values()
                       for name in ("commands", "echoes", "circulation")
                       for p in groups[name] if p["csv_column"]]
        self.assertEqual(len(with_column), 32)
        self.assertTrue(all(not p["replayable"] for p in with_column))


class ViewTests(unittest.TestCase):
    def test_healthy_read_reports_the_mockers_own_validity(self):
        view = service(FakeClient(state_reply=state([
            measured("cm.1.lwt_load", 95.2, expires_in_s=7.1)]))).mocker_view()
        self.assertTrue(view["reachable"])
        self.assertTrue(view["contract_ok"])
        self.assertIsNone(view["error"])
        self.assertEqual(view["run"], {"run_id": "run-42"})
        point = self._point(view, 1, "measured", "lwt_load")
        self.assertEqual(point["value"], 95.2)
        self.assertEqual(point["expires_in_s"], 7.1)
        self.assertTrue(point["live"])
        self.assertFalse(point["unreadable"])

    def test_an_expired_point_keeps_its_reason_and_loses_its_value(self):
        # Stopping the push past valid_for_s must show as unreadable, not as a
        # frozen plausible number. The reason separates a stalled scheduler
        # ("expired") from one that has not pushed yet ("never set").
        view = service(FakeClient(state_reply=state([
            measured("cm.1.lwt_load", None, unreadable="expired", expires_in_s=None),
            measured("cm.2.lwt_load", 44.2, unreadable="expired")]))).mocker_view()
        expired = self._point(view, 1, "measured", "lwt_load")
        self.assertTrue(expired["unreadable"])
        self.assertEqual(expired["unreadable_reason"], "expired")
        self.assertIsNone(expired["value"])
        # A value sent alongside an unreadable verdict is discarded, not displayed.
        contradictory = self._point(view, 2, "measured", "lwt_load")
        self.assertTrue(contradictory["unreadable"])
        self.assertIsNone(contradictory["value"])
        self.assertIsNone(contradictory["display_value"])

    def test_other_families_in_the_state_reply_are_ignored(self):
        # /v1/state carries every served family. Counting an Arctic point as live
        # would overstate how much of the ClimateMaster surface is actually set.
        view = service(FakeClient(state_reply=state([
            measured("cm.1.lwt_load", 95.2, expires_in_s=7.1),
            measured("arctic.1.water_tank_temp", 5.5, expires_in_s=9.0),
            measured("cm.9.lwt_load", 1.0)]))).mocker_view()
        self.assertEqual(view["counts"]["live"], 1)

    def test_cm_power_inversion_reaches_the_payload(self):
        # Reading emergency_shutdown straight through reports a shut-down unit as
        # started, which passes a wire check backwards. Silent, so asserted here.
        view = service(FakeClient(state_reply=state([
            {"key": "cm.1.emergency_shutdown", "class": "command", "type": "binary",
             "value": True, "unreadable": None, "expires_in_s": None,
             "last_writer": "controller", "last_write_age_s": 0.4}]))).mocker_view()
        point = self._point(view, 1, "commands", "emergency_shutdown")
        self.assertEqual(point["actuator"], "cm.power")
        self.assertIs(point["value"], True)
        self.assertEqual(point["display_value"], "shutdown")

    def test_unreachable_mocker_is_displayed_not_raised(self):
        view = service(FakeClient(raises=MockerUnavailable("connection refused"))).mocker_view()
        self.assertFalse(view["reachable"])
        self.assertIn("unreachable", view["error"])
        # The catalog still renders, so the dark-point inventory survives an outage.
        self.assertEqual(len(view["devices"]), 2)
        self.assertEqual(view["counts"]["dark"], 48)
        self.assertEqual(view["counts"]["live"], 0)
        self.assertFalse(self._point(view, 1, "measured", "lwt_load")["live"])

    def test_contract_error_is_reported_without_claiming_health(self):
        view = service(FakeClient(raises=MockerContractError(409, "contract", "speaks 2", {}))).mocker_view()
        self.assertTrue(view["reachable"])
        self.assertFalse(view["contract_ok"])
        self.assertIn("409", view["error"])

    def test_a_served_family_that_is_missing_is_an_error_not_a_pass(self):
        health = dict(HEALTH, families=["arctic"])
        view = service(FakeClient(health=health)).mocker_view()
        self.assertTrue(view["reachable"])
        self.assertIn("climate_master", view["error"])

    def test_family_switched_off_skips_the_call_and_says_why(self):
        class Exploding:
            def health(self):
                raise AssertionError("must not call the mocker for an unassigned family")
            state = health

        view = service(Exploding(), families=("arctic",)).mocker_view()
        self.assertFalse(view["climate_master_served"])
        self.assertIn("MOCKER_FAMILIES", view["error"])
        self.assertEqual(view["counts"]["live"], 0)

    def test_observed_writes_are_separate_from_what_the_mocker_holds(self):
        # Two different claims: the value is what the mocker holds now, the
        # observed write is what this run's tap saw Controller send.
        view = service(
            FakeClient(state_reply=state([
                {"key": "cm.1.mc_switch", "class": "command", "type": "binary", "value": True,
                 "unreadable": None, "expires_in_s": None, "last_writer": "controller", "last_write_age_s": 2.0}])),
            commands={"cm.1.mc_switch": {"value": True, "seq": 7, "observed": 12.5}},
        ).mocker_view()
        point = self._point(view, 1, "commands", "mc_switch")
        self.assertEqual(point["display_value"], "Cooling")
        self.assertEqual(point["observed_write"]["seq"], 7)
        self.assertIsNone(self._point(view, 1, "commands", "cc_mode")["observed_write"])

    def test_the_route_exposes_no_write(self):
        # The emulator must not be able to manufacture write-log traffic: the write
        # log is the only evidence a ClimateMaster wire check has.
        source = (Path(__file__).resolve().parents[1] /
                  "src/routes/climate_master_routes.py").read_text(encoding="utf-8")
        for verb in ("router.post", "router.put", "router.patch", "router.delete"):
            self.assertNotIn(verb, source)

    @staticmethod
    def _point(view, device_id, group, name):
        device = next(d for d in view["devices"] if d["device_id"] == device_id)
        return next(p for p in device[group] if p["point"] == name)


if __name__ == "__main__":
    unittest.main()
