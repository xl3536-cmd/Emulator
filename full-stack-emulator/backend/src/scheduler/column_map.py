"""Actuator vocabulary from Actuator-Column-Map.csv; no protocol writes here."""
from .conditions import number
from .model import ExpectedWrite, Refusal

PUMP_PREFIXES = {1: "Pump_1", 2: "Pump_2", 3: "Pump_3",
                 4: "Pump_4", 5: "Pump_5", 6: "Pump_6", 7: "Pump_7", 8: "Pump_8"}
VALVE_COLUMNS = {"pcm_1_3": "TESH_Control_Mode", "pcm_5_7": "TESC_Control_Mode",
                 "nordic": "NORD_Control_Mode", "climatemaster": "CM_Control_Mode"}
CM_COLUMNS = {
    "power": ("Emergency_Shutdown", 0), "mode": ("MC_Switch", 0),
    "setpoint.cooling": ("User_CL_Setpoint_F", 2), "setpoint.heating": ("User_HT_Setpoint_F", 2),
    "deadband.cld": ("CLD_F", .05), "deadband.htd": ("HTD_F", .05),
    "binary.cc_mode": ("CC_Mode", 0), "binary.hc_mode": ("HC_Mode", 0),
    "regime": ("Operating_Mode", 0), "low_temp.sub_mode": ("Low_Temp_Sub_Mode", 0),
    "low_temp.setpoint": ("Low_Temp_Cooling_Setpoint_F", .05),
    "low_temp.lower_cld": ("Low_Temp_Lower_CLD_F", .05),
    "low_temp.upper_cld": ("Low_Temp_Upper_CLD_F", .05),
    "low_temp.sync_cycles": ("Low_Temp_Sync_Cycles", 0),
    "low_temp.arm": ("Low_Temp_Armed", 0), "low_temp.disarm": ("Low_Temp_Armed", 0),
}
ARCTIC_COLUMNS = {"power": "Unit_OnOff", "mode": "Working_Mode", "setpoint.cooling": "Cooling_Setpoint_C",
                  "setpoint.hot_water": "Hot_Water_Setpoint_C", "temp_source": "Temp_Source_Mode"}
BACKEND_ONLY = {"cm." + key for key in CM_COLUMNS if key.startswith("low_temp.") or key == "regime"}


def flag(value):
    if value is None:
        return None
    if value is True or str(value).strip().lower() in ("1", "true", "on", "active"):
        return True
    if value is False or str(value).strip().lower() in ("0", "false", "off", "inactive"):
        return False
    return None


def normalize(actuator, value):
    if value is None or value == "--":
        return None
    if actuator == "arctic.power":
        return flag(value)
    if actuator == "cm.low_temp.sub_mode":
        text = str(value).strip().lower()
        return "dual" if text == "alternating" else text
    if actuator == "cm.power":
        text = str(value).lower()
        return text if text in ("shutdown", "startup") else {True: "shutdown", False: "startup"}.get(flag(value))
    if actuator == "cm.mode":
        text = str(value)
        return text if text in ("Cooling", "Heating") else {True: "Cooling", False: "Heating"}.get(flag(value))
    if actuator in ("cm.binary.cc_mode", "cm.binary.hc_mode", "cm.low_temp.arm", "cm.low_temp.disarm"):
        return flag(value)
    if actuator == "pump.operating_mode":
        value = number(value)
        return 1 if value in (1, 3, 4) else 2 if value == 2 else None
    if any(part in actuator for part in ("setpoint", "deadband", "control_mode", "lower_cld", "upper_cld", "sync_cycles")) and actuator != "valve.control_mode":
        return number(value)
    return str(value).strip()


def expected_write(step, pump_prefixes=None):
    actuator, target = step["actuator"], step.get("target", {})
    value = step.get("value")
    tolerance = 0.0
    try:
        if actuator.startswith("pump."):
            if type(target.get("pump_id")) is not int:
                raise Refusal("pump_id must be an integer")
            if actuator == "pump.operating_mode" and number(value) not in (1, 2):
                raise Refusal("the supplied reverse mapping supports pump Start (1) and Stop (2) actions only")
            suffix, tolerance = {"pump.operating_mode": ("ActualOperatingMode", 0),
                                 "pump.control_mode": ("ActualControlMode", 0),
                                 "pump.setpoint": ("UserSetPoint", .5)}[actuator]
            prefixes = PUMP_PREFIXES if pump_prefixes is None else pump_prefixes
            column = f"{prefixes[target['pump_id']]}_{suffix}"
        elif actuator == "valve.control_mode":
            if target.get("module") == "nordic":
                raise Refusal("Nordic valve module is locked in the supplied contract")
            column = VALVE_COLUMNS[target["module"]]
        elif actuator.startswith("cm."):
            suffix, tolerance = CM_COLUMNS[actuator[3:]]
            device = target.get("device_id", 1 if target.get("session") == "dual" or actuator == "cm.low_temp.sub_mode" else None)
            if device not in (1, 2):
                raise Refusal(f"{actuator} requires device_id 1/2 or session: dual")
            column = f"CM{device}_{suffix}"
            if actuator in ("cm.low_temp.arm", "cm.low_temp.disarm"):
                value = actuator.endswith(".arm")
        elif actuator.startswith("arctic."):
            if target.get("device_id") not in (1, 2):
                raise Refusal("Arctic requires device_id 1 or 2")
            column = f"ARC{target['device_id']}_{ARCTIC_COLUMNS[actuator[7:]]}"
            tolerance = .05 if ".setpoint." in actuator else 0
        else:
            raise Refusal(f"actuator {actuator!r} has no recorded column mapping")
    except (KeyError, TypeError) as exc:
        raise Refusal(f"unsupported actuator or target: {actuator} {target}") from exc
    if "band" in step:
        band = number(step["band"])
        if band is None or band < 0:
            raise Refusal(f"invalid action band {step['band']!r}")
        tolerance = band
    normalized = normalize(actuator, value)
    if normalized is None:
        raise Refusal(f"invalid value for {actuator}: {value!r}")
    return ExpectedWrite(actuator, target, normalized, column, tolerance)


def value_matches(expected, value):
    actual = normalize(expected.actuator, value)
    if actual is None:
        return False
    if type(actual) in (float, int) and type(expected.value) in (float, int):
        return abs(actual - expected.value) <= expected.tolerance
    return actual == expected.value


def tap_matches(expected, tap):
    if expected.actuator == "pump.operating_mode":
        return (tap.actuator == expected.actuator and dict(tap.target) == dict(expected.target)
                and number(tap.value) == expected.value)
    return (tap.actuator == expected.actuator and dict(tap.target) == dict(expected.target)
            and value_matches(expected, tap.value))
