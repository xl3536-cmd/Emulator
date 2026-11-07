from typing import Any, Dict

from pydantic import BaseModel, Field, model_validator

from grundfos_engine.group_config import validate_devices

from src.models.arctic import ArcticHpConfig
from src.models.climate_master import ClimateMasterConfig
from src.models.grundfos import GrundfosConfig
from src.models.leak_sensor import LeakSensorConfig, LeakSensorRuntimeState
from src.models.rtd import RTDConfig, RTDState
from src.models.valves import ValveConfig, ValveRuntimeState


class EmulatorConfig(BaseModel):
    rtd: RTDConfig
    valves: ValveConfig
    leak_sensors: LeakSensorConfig
    arctic_hp: ArcticHpConfig
    grundfos: GrundfosConfig = Field(default_factory=GrundfosConfig)
    climate_master: ClimateMasterConfig = Field(default_factory=ClimateMasterConfig)
    ui: Dict[str, str] = Field(default_factory=dict)
    device_names: Dict[str, str] = Field(default_factory=dict)
    startup_bindings: Dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_shared_adapters(self):
        """One trunk is one MS/TP address space.

        Each section validates itself, but only here are both visible at once --
        and a ClimateMaster unit sharing an adapter with a pump at the same MAC
        is exactly the collision neither section can see alone.
        """
        validate_devices(
            [device.model_dump() for device in self.grundfos.devices]
            + [device.model_dump() for device in self.climate_master.devices]
        )
        return self


class RuntimeSnapshot(BaseModel):
    rtd: RTDState
    valves: ValveRuntimeState
    leak_sensors: LeakSensorRuntimeState
    arctic_hp: Dict[str, Any]
    grundfos: Dict[str, Any] = Field(default_factory=dict)
    climate_master: Dict[str, Any] = Field(default_factory=dict)
    scheduling: Dict[str, Any] = Field(default_factory=dict)
