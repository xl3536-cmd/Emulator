#!/usr/bin/env python3
"""Validate one ClimateMaster heat pump config and build its worker environment.

The ClimateMaster counterpart to run.py's prepare(). The MS/TP transport half is
identical -- same adapter, same BASrouter, same Max Master -- because these
devices share the trunk with the Grundfos pumps. Only the application half
differs, and it mirrors cm_objects.h's CMConfig field for field.
"""
import math
from pathlib import Path

try:
    from .run import number
except ImportError:  # Direct CLI invocation
    from run import number

ROOT = Path(__file__).resolve().parent

# field -> (low, high) in degF, or counts for the pulse fault code.
ANALOG_FIELDS = {
    "cl_setpoint": (-100, 300),
    "ht_setpoint": (-100, 300),
    "cld": (0, 100),
    "htd": (0, 100),
    "lwt_source": (-100, 300),
    "lwt_load": (-100, 300),
    "pulse_signal_value": (0, 65535),
}

BOOLEAN_FIELDS = (
    "mc_switch", "cc_mode", "hc_mode", "emergency_shutdown",
    "test_mode", "rv_manual", "c1_manual", "c2_manual",
)


def cm_prepare(config, serial_port=None):
    """Return the cm_worker environment for one heat pump, validating as we go."""
    heat_pump = dict(config["heat_pump"])
    initial = dict(config["initial"])
    device = number(heat_pump["device_id"], "device_id", 0, 4194302, True)
    mac = number(heat_pump["mac"], "mac", 0, 127, True)
    maximum = number(config["max_master"], "max_master", 1, 127, True)
    if maximum < mac:
        raise ValueError("max_master must include the heat pump MAC and BASrouter MAC")
    frames = number(config["max_info_frames"], "max_info_frames", 1, 255, True)
    baud = number(config["baud"], "baud", 9600, 76800, True)
    if baud not in {9600, 19200, 38400, 76800}:
        raise ValueError("baud must be 9600, 19200, 38400 or 76800")
    name = heat_pump["name"]
    if (not isinstance(name, str) or not name or not name.isascii()
            or len(name) > 32 or any(ord(c) < 32 for c in name)):
        raise ValueError("heat pump name must be 1..32 printable ASCII characters")
    port = serial_port or config["serial_port"]
    if not isinstance(port, str) or not port:
        raise ValueError("serial_port is required")

    values = {
        "BACNET_IFACE": port, "BACNET_MSTP_BAUD": str(baud), "BACNET_MSTP_MAC": str(mac),
        "BACNET_MAX_MASTER": str(maximum), "BACNET_MAX_INFO_FRAMES": str(frames),
        "BACNET_APDU_TIMEOUT": "3000", "BACNET_APDU_RETRIES": "3",
        "CM_DEVICE_ID": str(device), "CM_NAME": name,
    }

    if set(initial) != set(ANALOG_FIELDS) | set(BOOLEAN_FIELDS):
        raise ValueError("initial settings do not match the ClimateMaster fields")
    for field, bounds in ANALOG_FIELDS.items():
        values["CM_" + field.upper()] = str(number(initial[field], field, *bounds))
    for field in BOOLEAN_FIELDS:
        if type(initial[field]) is not bool:
            raise ValueError(f"{field} must be true or false")
        values["CM_" + field.upper()] = str(int(initial[field]))
    if initial["cl_setpoint"] >= initial["ht_setpoint"]:
        # Not a firmware rule, but a cooling setpoint at or above the heating
        # setpoint means both calls can be satisfied at once; refuse it rather
        # than emulate a state the real unit is never commissioned into.
        raise ValueError("cl_setpoint must be below ht_setpoint")
    if not math.isfinite(initial["cld"]) or not math.isfinite(initial["htd"]):
        raise ValueError("deadbands must be finite")
    return values
