from typing import Any, Dict, List

from src.services.rtd_service import rtd_service


class RTDController:
    def set_board_bits(self, board_index: int, bits: List[int]) -> Dict[str, Any]:
        return rtd_service.set_board_bits(board_index, bits)


rtd_controller = RTDController()
