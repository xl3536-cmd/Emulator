"""Explicit measurement ownership. Recorded command/echo columns are never outputs."""
from dataclasses import dataclass
import json
from pathlib import Path

from .column_map import PUMP_PREFIXES
from .conditions import number
from .model import Refusal
from .mocker_client import MeasuredPusher, MockerClient, RunControl, WriteTap

CATALOG = json.loads((Path(__file__).parent / "contracts" / "mocker-points.json").read_text(encoding="utf-8"))
PUSH_POINTS = tuple(p for p in CATALOG["points"] if p["key"] in CATALOG["push_keys"])

# The mocker stands in for a transport, never for a device. Most families speak
# one, so naming the family in MOCKER_FAMILIES is the same as naming its wire.
# The Arctic speaks two: Modbus RTU holding registers, which this emulator
# serves itself on a real serial port, and the ESP32's HTTP control surface,
# which it cannot serve at all. Only the second is ever the mocker's.
#
# Owning the whole family instead cost a replay twice over: Controller's real register
# writes were discarded as the wrong evidence, so the first Arctic step failed
# the wire check, and replayed temperatures were pushed to the mocker while Controller
# read the local device's defaults over the wire. Both halves were silent.
MOCKER_ONLY_TRANSPORTS = {"arctic": frozenset({"esp32-http"})}
NATIVE = "native"


def transport_of(point):
    """The wire a point lives on. No explicit transport means the family's own protocol."""
    return (point.get("address") or {}).get("transport") or NATIVE


POINT_TRANSPORT = {(p["family"], p["name"]): transport_of(p) for p in CATALOG["points"]}


def mocker_owns(families, family, transport=NATIVE):
    """True when the mocker, not a wire this emulator drives, owns that transport.

    `families` is the configured MOCKER_FAMILIES. A family listed there is fully
    the mocker's unless MOCKER_ONLY_TRANSPORTS names the transports it may take.
    """
    if family not in families:
        return False
    partial = MOCKER_ONLY_TRANSPORTS.get(family)
    return partial is None or transport in partial
PUMP_MEASUREMENTS = {
    "FaultCodes": ("ai_0", 1), "WarningCodes": ("ai_1", 1), "Capacity": ("ai_3", 1),
    "Pressure": ("ai_4", 1 / 14.5), "Flow": ("ai_5", 1 / 4.4), "RelPerformance": ("ai_6", 1),
    "MotorCurrent": ("ai_10", 1), "Power": ("ai_13", 1), "PowerElectronicTemp": ("ai_18", 1),
    "Temperature": ("ai_22", 1), "SpecificEnergy": ("ai_26", 1), "TotalOperatingTime": ("ai_27", 1),
    "TotalOnTime": ("ai_28", 1), "RemoteTemperature2": ("ai_57", 1),
}


@dataclass(frozen=True)
class Binding:
    family: str
    device: object
    column: str
    field: object
    scale: float = 1.0


def pump_recording_prefixes(config):
    """Keep recording identity independent of display names and engine labels."""
    configured = {}
    for device in config.grundfos.devices:
        pid = device.pump.id
        prefix = getattr(device, 'recording_prefix', '').strip() or PUMP_PREFIXES.get(pid)
        if prefix:
            if prefix in configured.values():
                raise Refusal(f'Grundfos CSV column prefix {prefix!r} is assigned to more than one pump')
            configured[pid] = prefix
    return {**{pid: prefix for pid, prefix in PUMP_PREFIXES.items()
               if pid not in configured and prefix not in configured.values()}, **configured}


def output_bindings(config, timeline, families, excluded_rtd=()):
    result, warnings, errors = [], [], []
    unknown = set(excluded_rtd) - {s.sensor_name for s in config.rtd.sensors}
    if unknown:
        raise Refusal(f"unknown RTD exclusions: {sorted(unknown)}")
    for sensor in config.rtd.sensors:
        if sensor.sensor_name in excluded_rtd:
            warnings.append(f"RTD {sensor.sensor_name} explicitly excluded; its manual output is retained")
            continue
        if sensor.sensor_name not in timeline.header:
            errors.append(f"RTD {sensor.sensor_name}: no recorded column; explicitly exclude it or fix the recording")
            continue
        result.append(Binding("rtd", sensor.sensor_name, sensor.sensor_name, sensor.board_index))
        bad = next((r.index for r in timeline.rows if number(r.values[sensor.sensor_name]) is None), None)
        if bad is not None:
            errors.append(f"RTD {sensor.sensor_name}: unreadable at row {bad}; physical resistor boards cannot signal unreadable. Explicitly exclude this sensor to retain its manual output.")
    prefixes = pump_recording_prefixes(config)
    for device in config.grundfos.devices:
        pid = device.pump.id
        prefix = prefixes.get(pid)
        if prefix:
            for suffix, (field, scale) in PUMP_MEASUREMENTS.items():
                column = f"{prefix}_{suffix}"
                if column in timeline.header:
                    result.append(Binding("pump", pid, column, field, scale))
    configured_pumps = {d.pump.id for d in config.grundfos.devices}
    recorded_pumps = {pid for pid, prefix in prefixes.items() if any(h.startswith(prefix + "_") for h in timeline.header)}
    if recorded_pumps - configured_pumps:
        errors.append(f"Recording includes unconfigured Grundfos pump IDs {sorted(recorded_pumps - configured_pumps)}. Add the Controller pump presets on the Grundfos page and assign their physical adapters.")
    arctic_ids = {d.device_id for d in config.arctic_hp.devices}
    for point in PUSH_POINTS:
        family = point["family"]
        if point["csv_column"] not in timeline.header:
            continue
        if mocker_owns(families, family, transport_of(point)):
            result.append(Binding("mocker", family, point["csv_column"], point["key"]))
        elif family == "arctic" and point["device_id"] in arctic_ids:
            result.append(Binding("arctic", point["device_id"], point["csv_column"], point["address"]["register"]))
        elif family == "climate_master":
            errors.append("ClimateMaster measurements require climate_master in MOCKER_FAMILIES; no local ClimateMaster protocol emulator exists")
    if not result:
        errors.append("no recorded measurements match the configured rig")
    return tuple(result), warnings, list(dict.fromkeys(errors))


class CompositeRigOutput:
    def __init__(self, emulator, settings):
        self.emulator, self.settings = emulator, settings
        self.bindings = ()
        self.factor = 1
        self.pusher = MeasuredPusher(settings.mocker_url, settings.feed_timeout_s)
        self.control = RunControl(settings.mocker_url, settings.feed_timeout_s)
        self.mocker = MockerClient(settings.mocker_url, "emulator", settings.feed_timeout_s)
        self.tap = WriteTap(settings.mocker_url, settings.feed_timeout_s)
        self.last_values = {}
        self.last_row = None
        self.run_id = None

    def configure(self, bindings, factor):
        self.bindings, self.factor = bindings, factor
        self.last_values = {}

    @property
    def uses_mocker(self):
        return bool(self.settings.mocker_families)

    def check_ready(self, check_pumps=True):
        if any(b.family == "rtd" for b in self.bindings):
            driver = self.emulator.rtd_manager.sensor.driver
            if not driver.hardware_available or driver.hardware_error:
                raise Refusal(f"RTD output unavailable: {driver.hardware_error or 'shift-register driver offline'}")
        pumps = {b.device for b in self.bindings if b.family == "pump"}
        snapshot = self.emulator.grundfos_manager.snapshot()["devices"]
        live = {d["id"] for d in snapshot if d["live"]}
        if check_pumps and not pumps <= live:
            raise Refusal(f"start Grundfos adapter groups for pump IDs {sorted(pumps - live)} before preparing")
        local = {d["id"] for d in snapshot if d["id"] in pumps and d.get("values", {}).get("binaryInput,0") != 1}
        if check_pumps and local:
            raise Refusal(f"enable BusControl on pump IDs {sorted(local)} before preparing; Controller must own their command feedback")
        if any(b.family == "arctic" for b in self.bindings) and not self.emulator.arctic_hp_manager.server_runner.running:
            raise Refusal("start the Arctic RTU server before preparing a wired Arctic replay")
        if self.uses_mocker:
            health = self.mocker.check_ready(self.settings.mocker_families)
            if set(health.get("families", [])) != set(self.settings.mocker_families):
                raise Refusal(f"mocker family mismatch: expected {self.settings.mocker_families}, got {health.get('families')}")
            run = health.get("run") or {}
            active_run = run.get("run_id") if isinstance(run, dict) else run
            if active_run:
                raise Refusal(f"mocker already has active run {active_run}; end that run before preparing")
        return True

    def apply_baseline(self, plan, reset_mocker=False):
        """Put the emulated rig at Controller's attested baseline, then release it.

        Controller's baseline is "all valves open, all pumps off", and both halves are
        written. Asserting only the valves leaves its pump-stop gate reading a
        pump whose state nothing established, and the first valve move of every
        procedure parks on that gate.

        Nothing else is written. Controller owns every command for the rest of the run
        -- pump operating mode, control mode and setpoint, and the valve
        positions -- so none of them is seeded from the recording here. Seeding
        them would let a setup step confirm against a value the emulator
        supplied rather than one Controller wrote, which passes a step whose work
        never happened.

        BusControl stays: it is the emulator declaring that Controller owns its
        commands, which is the opposite of writing one. Arctic power is left
        alone deliberately -- Controller's apply_baseline does not assert it either,
        because the run checks it live at start.
        """
        baseline = plan.get('baseline', {})
        if baseline:
            self.emulator.valve_manager.check_baseline_positions(baseline)
        configured = self.emulator.config.grundfos.devices
        pumps = {device.pump.id for device in configured}
        result = self.emulator.grundfos_manager.prepare_for_schedule(pumps) if pumps else {}
        # Pumps before valves, in the order the rig itself requires: BusControl
        # is on by now, so these land as the commands Controller will read back when
        # its pump-stop gate checks the module before moving a valve.
        for pid, values in plan.get('baseline_pumps', {}).items():
            for field, value in values.items():
                self.emulator.grundfos_manager.set_value(int(pid), field, value)
        # Baseline only. `plan['commands']` is row zero and is never written:
        # reset seeds a value with no write-log event, so a recorded command
        # pushed back here reads as a value Controller never sent and cannot be told
        # apart from one it did. Every other command point is left empty, which
        # is what the mocker's contract says a command with no starting state
        # looks like -- no response until Controller writes it.
        commands = plan.get('baseline_commands', {})
        if self.uses_mocker and (commands or reset_mocker):
            self.control.reset(commands=commands)
            state = {p['key']: p for p in self.mocker.state().get('points', [])}
            missing = [key for key, value in commands.items() if key not in state
                       or state[key].get('value') != value or state[key].get('unreadable')]
            if missing:
                raise Refusal(f'mocker initialization did not confirm baseline values for {missing}')
        if baseline:
            self.emulator.valve_manager.apply_baseline(baseline)
        return result

    def apply_row(self, row):
        rtd, pumps, arctic, mocked = {}, {}, {}, {}
        for binding in self.bindings:
            value = number(row.values.get(binding.column))
            if value is None:
                if binding.family in ("rtd", "pump", "arctic"):
                    # Local devices cannot encode an unreadable value. Stop instead
                    # of replacing it with zero or silently leaving stale feedback.
                    raise Refusal(f"row {row.index}: {binding.column} unreadable on {binding.family} output")
                continue
            value *= binding.scale
            if binding.family == "rtd":
                rtd[binding.device] = value
            elif binding.family == "pump":
                pumps.setdefault(binding.device, {})[binding.field] = value
            elif binding.family == "arctic":
                arctic.setdefault(binding.device, {})[binding.field] = value
            else:
                mocked[binding.field] = value
        if self.uses_mocker:
            self.pusher.push(mocked, valid_for_s=max(5.0, 3 * self.settings.row_interval_s / self.factor), row_index=row.index)
        for pid, values in pumps.items():
            # One atomic IPC update per pump, with one acknowledgement. Commands
            # are never replaced. The engine holds these samples and suppresses
            # running measurements while stopped, reacting to controller writes
            # immediately even when the scheduler is holding the same CSV row.
            self.emulator.grundfos_manager.set_schedule_values(pid, values)
        for device, values in arctic.items():
            target = self.emulator.arctic_hp_manager.devices[device]
            for address, value in values.items():
                target.set_display_value(address, value)
        if rtd:
            self.emulator.rtd_manager.apply_temperature_row(rtd)
        self.last_row = row.index
        self.last_values = {"rtd": rtd, "pumps": pumps, "arctic": arctic, "mocker": mocked}

    def start_run(self, run_id):
        if self.uses_mocker:
            self.mocker.check_ready(self.settings.mocker_families)
            self.control.start(run_id)
        self.run_id = run_id

    def end_run(self, run_id):
        if self.uses_mocker and self.run_id == run_id:
            self.control.end(run_id)
        self.run_id = None

    def release(self):
        # Valves are not restored: they are wherever Controller's own commands left
        # them, which is the honest state of the rig after a run.
        for pid in {b.device for b in self.bindings if b.family == "pump"}:
            self.emulator.grundfos_manager.clear_schedule_values(pid)
