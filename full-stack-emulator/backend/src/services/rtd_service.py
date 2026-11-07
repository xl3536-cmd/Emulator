from typing import Any, Dict, List

from src.managers.emulator_manager import emulator_manager
from src.services.rig_access import manual_rig_write


class RTDService:
    @manual_rig_write
    def set_board_bits(self, board_index: int, bits: List[int]) -> Dict[str, Any]:
        emulator_manager.sync_scheduling_manager.require_manual_access()
        emulator_manager.rtd_manager.set_board_bits(board_index, bits)
        snapshot = emulator_manager.rtd_manager.snapshot()
        return {
            "board_index": board_index,
            "bits": bits,
            "hardware_available": snapshot.hardware_available,
            "hardware_error": snapshot.hardware_error,
            "output_source": snapshot.output_source,
            "frame_bytes": snapshot.frame_bytes,
        }


rtd_service = RTDService()
