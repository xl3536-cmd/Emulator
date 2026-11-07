from typing import List

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from src.controllers.rtd_controller import rtd_controller


class BoardBitsPayload(BaseModel):
    bits: List[int]


router = APIRouter(prefix="/api/runtime/rtd", tags=["RTD"])


@router.post("/csv", include_in_schema=False)
@router.post("/csv/clear", include_in_schema=False)
@router.post("/playback", include_in_schema=False)
def retired_csv_playback():
    # A cached frontend must fail explicitly instead of starting another owner.
    raise HTTPException(status_code=410, detail="Board-code CSV playback was retired. Reload the frontend and use Scheduling (/api/runtime/scheduling).")


@router.post("/boards/{board_index}")
def set_rtd_board_bits(board_index: int, payload: BoardBitsPayload):
    return rtd_controller.set_board_bits(board_index, payload.bits)
