from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from src.controllers.scheduling_controller import scheduling_controller
from src.models.scheduling import SchedulePayload
from src.services.scheduling_service import scheduling_service
from src.scheduler.model import Refusal

router = APIRouter(prefix="/api/runtime/scheduling", tags=["Synchronized scheduling"])


@router.get("")
async def status():
    return scheduling_controller.status()


@router.post("/preview")
async def preview(payload: SchedulePayload):
    try:
        return await scheduling_controller.preview(payload.model_dump())
    except Refusal as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/prepare")
async def prepare(payload: SchedulePayload):
    return await scheduling_controller.prepare(payload.model_dump())


@router.post("/stop")
async def stop():
    return await scheduling_controller.stop()


@router.post("/clear")
async def clear():
    return await scheduling_controller.clear()


@router.get("/log")
async def download_log():
    path = scheduling_service.manager.journal.path
    if path is None or not path.is_file():
        raise HTTPException(status_code=404, detail="No synchronized run log exists yet")
    return FileResponse(path, filename=path.name, media_type="application/x-ndjson")
