"""Saved ClimateMaster settings, shaped like the Grundfos device config.

Field names are Controller's point keys from climate_master_hp_manager.POINT_MAP, so a
card value and a BACnet register are provably the same thing. Temperatures and
deadbands are degF throughout, matching Controller's ClimateMasterHeatPump model.
"""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from grundfos_engine.group_config import validate_devices


class HeatPumpModel(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class HeatPumpIdentity(HeatPumpModel):
    id: int = Field(default=1, ge=1, le=1000000)
    name: str = "ClimateMaster Heat Pump 1"
    device_id: int = Field(default=101034, ge=0, le=4194302)
    mac: int = Field(default=34, ge=0, le=127)
    display_side: Literal["left", "right"] = "left"


class HeatPumpInitial(HeatPumpModel):
    # analog-value registers, degF (pulse_signal_value is a fault code)
    cl_setpoint: float = Field(default=45, ge=-100, le=300)
    ht_setpoint: float = Field(default=110, ge=-100, le=300)
    cld: float = Field(default=4, ge=0, le=100)
    htd: float = Field(default=4, ge=0, le=100)
    lwt_source: float = Field(default=50, ge=-100, le=300)
    lwt_load: float = Field(default=48, ge=-100, le=300)
    pulse_signal_value: float = Field(default=0, ge=0, le=65535)

    # binary-value command registers
    mc_switch: bool = False          # ON = Cooling, OFF = Heating
    cc_mode: bool = False
    hc_mode: bool = False
    emergency_shutdown: bool = False
    test_mode: bool = False
    rv_manual: bool = False
    c1_manual: bool = False
    c2_manual: bool = False

    @model_validator(mode="after")
    def validate_setpoint_order(self):
        if self.cl_setpoint >= self.ht_setpoint:
            raise ValueError("cl_setpoint must be below ht_setpoint")
        return self


class ClimateMasterDeviceConfig(HeatPumpModel):
    # Present so a device dict is self-describing once it reaches the shared
    # group validator, which dispatches on this field.
    kind: Literal["climate_master"] = "climate_master"
    serial_port: str = Field(default="/dev/ttyUSB0", min_length=1)
    baud: Literal[9600, 19200, 38400, 76800] = 9600
    max_master: int = Field(default=127, ge=1, le=127)
    max_info_frames: int = Field(default=1, ge=1, le=255)
    router_mac: int = Field(default=40, ge=0, le=127)
    heat_pump: HeatPumpIdentity = Field(default_factory=HeatPumpIdentity)
    initial: HeatPumpInitial = Field(default_factory=HeatPumpInitial)


class ClimateMasterConfig(HeatPumpModel):
    devices: list[ClimateMasterDeviceConfig] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_groups(self):
        validate_devices([device.model_dump() for device in self.devices])
        return self
