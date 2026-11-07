"""Process/pipe adapter for the bundled C MS/TP engine; no fake BACnet server."""
from collections import deque
import copy
import json
import math
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import threading
import time

from src.sensors.climate_master import points as cm_points
from src.sensors.grundfos.points import POINTS, SIMULATION_FIELDS


ENGINE_ROOT = Path(__file__).resolve().parents[3] / "grundfos_engine"
OBJECT_KEYS = {point["object"] for point in POINTS}
SIMULATION_KEYS = {field["field"] for field in SIMULATION_FIELDS}
OVERRIDE_KEYS = {point["field"] for point in POINTS if (point.get("field") or "").startswith("ai_")}

# One adapter is one MS/TP trunk, so a group may hold Grundfos pumps and
# ClimateMaster heat pumps at once. Each kind has its own object model, so
# snapshots are validated against the key set for the kind that sent them.
# Engine device labels are "<letter><profile id>" -- see run_group.KIND_LETTERS.
KIND_LETTERS = {"grundfos": "g", "climate_master": "c"}
LETTER_KINDS = {letter: kind for kind, letter in KIND_LETTERS.items()}
IDENTITY_KEYS = {"grundfos": "pump", "climate_master": "heat_pump"}

KIND_OBJECT_KEYS = {
    "grundfos": OBJECT_KEYS,
    "climate_master": {point["object"] for point in cm_points.POINTS},
}
KIND_SIMULATION_KEYS = {
    "grundfos": SIMULATION_KEYS,
    "climate_master": {field["field"] for field in cm_points.SIMULATION_FIELDS},
}


def device_key(kind, pid):
    """Stable per-device key: profile IDs repeat across kinds, so letter them."""
    return f"{KIND_LETTERS[kind]}{pid}"


def split_device_key(key):
    """('c', 2) -> ('climate_master', 2). Raises ValueError on anything else."""
    text = str(key)
    if len(text) < 2 or text[0] not in LETTER_KINDS or not text[1:].isdigit():
        raise ValueError(f"Malformed device key {key!r}")
    return LETTER_KINDS[text[0]], int(text[1:])


def config_kind(config):
    return config.get("kind", "grundfos")


def config_key(config):
    kind = config_kind(config)
    return device_key(kind, config[IDENTITY_KEYS[kind]]["id"])


def numeric_snapshot(data, expected):
    return isinstance(data, dict) and set(data) == expected and all(
        type(value) in (int, float) and math.isfinite(value) for value in data.values()
    )


class PumpTransportError(RuntimeError):
    pass


class AdapterGroup:
    def __init__(self, port, configs, on_write=None):
        self.port = port
        self.configs = copy.deepcopy(configs)
        self.process = None
        self.reader = None
        self.directory = None
        self.condition = threading.Condition()
        self.command_lock = threading.Lock()
        self.ready = False
        self.stopping = False
        self.error = None
        self.logs = deque(maxlen=60)
        self.objects = {}
        self.simulation = {}
        self.overrides = {}
        self.updated = {}
        self.pending = None
        self.on_write = on_write

    @staticmethod
    def availability():
        if sys.platform != "linux":
            return False, "MS/TP requires Raspberry Pi OS/Linux. Configuration can be edited here."
        missing = [name for name in ("mstp_bus", "pump_worker") if not (ENGINE_ROOT / "build" / name).is_file()]
        if missing:
            return False, "Build the bundled engine first: cd backend/grundfos_engine && python3 build.py"
        return True, "MS/TP binaries available; Start checks the adapter and permissions."

    def alive(self):
        return self.process is not None and self.process.poll() is None

    def start(self):
        available, message = self.availability()
        if not available:
            self.error = message
            raise PumpTransportError(message)
        try:
            self.directory = tempfile.TemporaryDirectory(prefix="grundfos-web-")
            config_path = Path(self.directory.name) / "devices.json"
            config_path.write_text(json.dumps({"devices": self.configs}), encoding="utf-8")
            self.process = subprocess.Popen(
                [sys.executable, "-u", str(ENGINE_ROOT / "run_group.py"),
                 "--config", str(config_path), "--serial-port", self.port, "--interactive"],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace", bufsize=1,
                start_new_session=True,
            )
            self.reader = threading.Thread(target=self._read_output, name="grundfos-output", daemon=True)
            self.reader.start()
            expected = {config_key(cfg) for cfg in self.configs}
            with self.condition:
                finished = self.condition.wait_for(
                    lambda: (self.ready and expected <= self.objects.keys()) or self.error or not self.alive(),
                    timeout=12,
                )
                if not finished or self.error or not self.alive():
                    raise PumpTransportError(self.error or "Pump group did not become ready within 12 seconds")
        except (OSError, RuntimeError) as exc:
            self.error = str(exc)
            self.stop()
            raise PumpTransportError(str(exc)) from exc

    def _read_output(self):
        try:
            for line in self.process.stdout:
                self._handle_line(line.strip())
        except (OSError, ValueError) as exc:
            with self.condition:
                self.error = str(exc)
        finally:
            self.process.wait()
            with self.condition:
                self.ready = False
                if not self.stopping and not self.error:
                    self.error = f"Adapter group exited ({self.process.returncode})"
                self.condition.notify_all()

    def _handle_line(self, line):
        with self.condition:
            if line.startswith("BUS BUS_READY "):
                self.ready = True
            elif line.startswith("DEVICE "):
                try:
                    _, pid_text, content = line.split(" ", 2)
                    pid = pid_text
                    device_kind, _ = split_device_key(pid)
                    if pid not in {config_key(cfg) for cfg in self.configs}:
                        raise ValueError("Unknown device in engine output")
                    kind, _, payload = content.partition(" ")
                    if kind in ("OBJECTS", "SIMULATION", "OVERRIDES"):
                        data = json.loads(payload)
                        if kind == "OBJECTS":
                            if not numeric_snapshot(data, KIND_OBJECT_KEYS[device_kind]):
                                raise ValueError("Invalid object snapshot")
                            self.objects[pid] = data
                            self.updated[pid] = time.monotonic()
                        elif kind == "SIMULATION":
                            if not numeric_snapshot(data, KIND_SIMULATION_KEYS[device_kind]):
                                raise ValueError("Invalid simulation snapshot")
                            self.simulation[pid] = data
                        else:
                            if not isinstance(data, list) or any(not isinstance(item, str) or item not in OVERRIDE_KEYS for item in data):
                                raise ValueError("Invalid override snapshot")
                            self.overrides[pid] = data
                            if self.pending and self.pending["pid"] == pid and self.pending.get("ack"):
                                self.pending["done"] = True
                    elif kind == "APPLIED":
                        field = payload.split()[0]
                        if self.pending and self.pending["pid"] == pid and self.pending["field"] == field:
                            self.pending["ack"] = True
                    elif kind == "WRITE":
                        data = json.loads(payload)
                        if not isinstance(data, dict) or set(data) != {"type", "instance", "priority", "value"}:
                            raise ValueError("Invalid controller-write event")
                        if self.on_write:
                            self.on_write(pid, data)
                    elif kind == "ERROR":
                        self.logs.append(line)
                        if self.pending and self.pending["pid"] == pid:
                            self.pending["error"] = payload
                    elif kind != "STATE":
                        self.logs.append(line)
                except (ValueError, IndexError, TypeError, KeyError):
                    self.error = "Invalid state received from device engine; rebuild the bundled engine."
            else:
                self.logs.append(line)
                if "ERROR" in line:
                    self.error = line
            self.condition.notify_all()

    def edit(self, pid, field, value):
        return self._command(pid, field, f"set {pid} {field} {value:.17g}\n", value)

    def measure(self, pid, values):
        pairs = " ".join(f"{field} {value:.17g}" for field, value in sorted(values.items()))
        return self._command(pid, "measurements", f"measure {pid} {pairs}\n", dict(values))

    def _command(self, pid, field, command, value):
        # One outstanding command per adapter; acknowledgements cannot cross requests.
        with self.command_lock:
            with self.condition:
                if not self.alive() or not self.ready or self.stopping or self.error:
                    raise PumpTransportError(self.error or "Start the adapter group first")
                pending = {"pid": pid, "field": field}
                self.pending = pending
                try:
                    self.process.stdin.write(command)
                    self.process.stdin.flush()
                    received = self.condition.wait_for(
                        lambda: pending.get("done") or pending.get("error") or self.error or not self.alive(),
                        timeout=5,
                    )
                    if pending.get("error"):
                        raise ValueError(pending["error"])
                    if self.error or not self.alive():
                        raise PumpTransportError(self.error or "Adapter group exited")
                    if not received:
                        # Never accept a late acknowledgement as the next command's result.
                        self.error = "Live edit acknowledgement timed out; stop and restart this adapter group."
                        raise PumpTransportError(self.error)
                    return {"success": True, "field": field, "value": value}
                except OSError as exc:
                    self.error = str(exc)
                    raise PumpTransportError(str(exc)) from exc
                finally:
                    self.pending = None

    def stop(self):
        with self.condition:
            self.stopping = True
            self.ready = False
        if self.alive():
            self.process.terminate()  # run_group handles SIGTERM and reaps workers.
            try:
                self.process.wait(timeout=4)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(self.process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                self.process.wait(timeout=2)
        if self.reader:
            self.reader.join(timeout=2)
        if self.process:
            for stream in (self.process.stdin, self.process.stdout):
                if stream:
                    stream.close()
        if self.directory:
            self.directory.cleanup()
            self.directory = None

    def snapshot(self):
        with self.condition:
            alive = self.alive()
            return dict(serial_port=self.port, running=alive and self.ready and not self.stopping and not self.error,
                        active=alive, error=self.error, logs=list(self.logs),
                        devices={pid: dict(values=copy.deepcopy(values),
                                          simulation=copy.deepcopy(self.simulation.get(pid, {})),
                                          overrides=list(self.overrides.get(pid, [])),
                                          live=alive and self.ready and not self.error and not self.stopping and
                                          time.monotonic() - self.updated.get(pid, 0) < 5)
                                 for pid, values in self.objects.items()})
