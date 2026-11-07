from fastapi import APIRouter, HTTPException
from src.managers.grundfos_manager import GrundfosConfigConflict

from src.controllers.config_controller import config_controller
from src.models.config import EmulatorConfig
from src.models.valves import ValveConfigError


router = APIRouter(prefix="/api/config", tags=["Config"])


@router.get("", response_model=EmulatorConfig)
def get_config():
    return config_controller.get_config()


@router.put("", response_model=EmulatorConfig)
def update_config(config: EmulatorConfig):
    try:
        return config_controller.update_config(config)
    except GrundfosConfigConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValveConfigError as exc:
        raise HTTPException(422, str(exc)) from exc
