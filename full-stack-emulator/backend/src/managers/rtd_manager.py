from typing import Dict, List

from src.models.config import RTDConfig
from src.sensors.rtd.sensor import RTDEmulatorSensor


class RTDManager:
    def __init__(self, config: RTDConfig):
        self.sensor = RTDEmulatorSensor(config)

    def apply_config(self, config: RTDConfig) -> None:
        self.sensor.apply_config(config)

    def set_board_bits(self, board_index: int, bits: List[int]) -> None:
        self.sensor.set_board_bits(board_index, bits)

    def restore_config_output(self) -> None:
        self.sensor.restore_config_output()

    def apply_temperature_row(self, values: Dict[str, float]) -> Dict[str, int]:
        return self.sensor.apply_temperature_row(values)

    def snapshot(self):
        return self.sensor.snapshot()

    def close(self) -> None:
        self.sensor.close()
