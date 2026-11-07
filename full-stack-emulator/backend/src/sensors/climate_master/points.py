"""Card metadata for ClimateMaster heat pumps.

Every entry is a transcription of Controller's climate_master_hp_manager.POINT_MAP.
`field` is that map's key, so a card control, a snapshot entry and a BACnet
register are the same thing by construction. Temperatures are degF, matching
Controller's ClimateMasterHeatPump model.

Object types are analog-value / binary-value / binary-output -- deliberately
unlike the Grundfos profile. The two device kinds share a trunk, not a model.
"""
import math

ON_OFF = {0: "OFF", 1: "ON"}
MODE_CALL = {0: "Heating", 1: "Cooling"}


def point(kind, instance, name, field, unit="", minimum=0, maximum=1000000,
          choices=None, writable=False):
    """`writable` means Controller issues WriteProperty against this register."""
    return dict(object=f"{kind},{instance}", name=name, unit=unit, field=field,
                minimum=minimum, maximum=maximum, choices=choices, writable=writable)


POINTS = [
    # Compressor and reversing-valve status. binary-OUTPUT per Controller's note that
    # the authoritative register table says output, not value. Read-only here:
    # they are derived from the commands, exactly as the real unit derives them.
    point("binaryOutput", 2, "Compressor 1 status", "c1_status", choices=ON_OFF),
    point("binaryOutput", 3, "Compressor 2 status", "c2_status", choices=ON_OFF),
    point("binaryOutput", 4, "Reversing valve", "rv_status", choices=MODE_CALL),

    # Operator command registers -- the writable set.
    point("binaryValue", 7, "MC switch", "mc_switch", choices=MODE_CALL, writable=True),
    point("binaryValue", 8, "Emergency shutdown", "emergency_shutdown", choices=ON_OFF, writable=True),
    point("binaryValue", 9, "Cooling call", "cc_mode", choices=ON_OFF, writable=True),
    point("binaryValue", 10, "Heating call", "hc_mode", choices=ON_OFF, writable=True),
    point("binaryValue", 4, "System reset", "system_reset", choices=ON_OFF, writable=True),
    point("binaryValue", 22, "Fault count reset", "fault_count_reset", choices=ON_OFF, writable=True),
    point("binaryValue", 29, "Test mode", "test_mode", choices=ON_OFF, writable=True),
    point("binaryValue", 25, "Reversing valve manual", "rv_manual", choices=MODE_CALL, writable=True),
    point("binaryValue", 26, "Compressor 1 manual", "c1_manual", choices=ON_OFF, writable=True),
    point("binaryValue", 27, "Compressor 2 manual", "c2_manual", choices=ON_OFF, writable=True),

    # Alarms.
    point("binaryValue", 1, "Alarm state", "alarm_state", choices=ON_OFF),
    point("binaryValue", 21, "Lockout alarm", "lockout_alarm", choices=ON_OFF),
    point("binaryValue", 23, "Compressor 1 cycle alarm", "c1_cycle_alarm", choices=ON_OFF),
    point("binaryValue", 24, "Compressor 2 cycle alarm", "c2_cycle_alarm", choices=ON_OFF),
    point("binaryValue", 4000000, "Module halted program", "module_halted_program", choices=ON_OFF),
    point("binaryValue", 4000001, "All programs stopped", "all_programs_stopped_alarm", choices=ON_OFF),
    point("binaryValue", 4000002, "Duplicate address", "duplicate_address_alarm", choices=ON_OFF),
    point("binaryValue", 4000003, "Locked I/O", "locked_io_alarm", choices=ON_OFF),
    point("binaryValue", 4000004, "Control program alarm", "control_program_alarm", choices=ON_OFF),
    point("binaryValue", 4000005, "Program stopped", "program_stopped_alarm", choices=ON_OFF),
    point("binaryValue", 4000006, "Excessive COV", "excessive_cov_alarm", choices=ON_OFF),

    # Setpoints. The actual pair is occupancy-adjusted and read-only; Controller
    # write-verifies against the COMMAND pair because MPC firmware can clamp
    # the actual value independently.
    point("analogValue", 1, "Actual cooling setpoint", "actual_cl_setpoint", "degF", -100, 300),
    point("analogValue", 2, "Actual heating setpoint", "actual_ht_setpoint", "degF", -100, 300),
    point("analogValue", 3, "Cooling setpoint command", "cl_setpoint_command", "degF", -100, 300, writable=True),
    point("analogValue", 5, "Heating setpoint command", "ht_setpoint_command", "degF", -100, 300, writable=True),
    point("analogValue", 6, "Pulse signal (last fault code)", "pulse_signal_value", "", 0, 65535),
    point("analogValue", 22, "Cooling differential", "cld", "degF", 0, 100, writable=True),
    point("analogValue", 23, "Heating differential", "htd", "degF", 0, 100, writable=True),

    # Leaving water temperatures. analog-value,35 is a distinct "EWT Load
    # Status" point in the register table and is deliberately absent.
    point("analogValue", 34, "LWT load coil", "lwt_load", "degF", -100, 300),
    point("analogValue", 36, "LWT source coil", "lwt_source", "degF", -100, 300),

    # Fault and cycle counters.
    point("analogValue", 11, "High pressure faults", "hp_fault_counter", "", 0, 65535),
    point("analogValue", 12, "Low pressure faults", "lp_fault_counter", "", 0, 65535),
    point("analogValue", 13, "Low temp 1 faults", "lt1_fault_counter", "", 0, 65535),
    point("analogValue", 14, "Low temp 2 faults", "lt2_fault_counter", "", 0, 65535),
    point("analogValue", 15, "Condensate faults", "co_fault_counter", "", 0, 65535),
    point("analogValue", 16, "Over/under voltage faults", "ouv_fault_counter", "", 0, 65535),
    point("analogValue", 17, "Unit performance faults", "ups_fault_counter", "", 0, 65535),
    point("analogValue", 18, "Swapped low temp faults", "swapped_lt_fault_counter", "", 0, 65535),
    point("analogValue", 19, "Compressor 1 cycles", "c1_cycle_counter", "", 0, 1000000),
    point("analogValue", 20, "Compressor 2 cycles", "c2_cycle_counter", "", 0, 1000000),
]

# Startup values the card edits; these seed the worker, not the live objects.
SIMULATION_FIELDS = [
    dict(field="cl_setpoint", name="Cooling setpoint (degF)", minimum=-100, maximum=300),
    dict(field="ht_setpoint", name="Heating setpoint (degF)", minimum=-100, maximum=300),
    dict(field="cld", name="Cooling differential (degF)", minimum=0, maximum=100),
    dict(field="htd", name="Heating differential (degF)", minimum=0, maximum=100),
    dict(field="lwt_source", name="LWT source coil (degF)", minimum=-100, maximum=300),
    dict(field="lwt_load", name="LWT load coil (degF)", minimum=-100, maximum=300),
]

# Derived from the commands by cm_objects.c; pinning them from the card would
# make the snapshot disagree with the registers Controller reads.
DERIVED_FIELDS = {"c1_status", "c2_status", "rv_status", "alarm_state"}


def validate_edit(field, value):
    """Return (field, value) for a card edit, or raise ValueError.

    Unlike the Grundfos card there is no release/override protocol: every
    ClimateMaster register either holds a commanded value or is derived, so
    there is no priority array to relinquish.
    """
    fields = {p["field"]: p for p in POINTS if p.get("field")}
    fields.update({p["field"]: p for p in SIMULATION_FIELDS})
    if field not in fields:
        raise ValueError("Unknown heat pump field")
    if field in DERIVED_FIELDS:
        raise ValueError(f"{field} is derived from the commands and cannot be set directly")
    if value is None:
        raise ValueError("ClimateMaster registers cannot be released; write a value instead")
    if isinstance(value, bool):
        value = int(value)
    if not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError("Value must be a finite number")
    item = fields[field]
    if item.get("choices"):
        if value not in item["choices"]:
            raise ValueError("Unsupported state")
    elif not item["minimum"] <= value <= item["maximum"]:
        raise ValueError(f"Value must be between {item['minimum']} and {item['maximum']}")
    if field.endswith("_counter") and value != int(value):
        raise ValueError("Counters must be integers")
    return field, value
