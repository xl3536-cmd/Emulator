"""ClimateMaster operator surface. Read-only against the controller-mocker.

There is deliberately no POST here. The emulator reads the mocker's state and its
health; it never writes a ClimateMaster point from this surface. Measured values
reach the mocker only through the scheduler's row push, and command values only
through Controller's own BACnet writes -- which is what makes the write log usable as
wire-check evidence.
"""
from fastapi import APIRouter

from src.controllers.climate_master_controller import climate_master_controller

router = APIRouter(prefix="/api/runtime/climate-master", tags=["ClimateMaster"])


@router.get("/mocker")
def mocker_view():
    """Every ClimateMaster point the mocker holds, plus connection health.

    Defined sync on purpose: the mocker call is blocking urllib, and FastAPI runs a
    sync endpoint in its threadpool. Declaring it async would block the event loop
    that the scheduler's own producers run on.
    """
    return climate_master_controller.mocker_view()
