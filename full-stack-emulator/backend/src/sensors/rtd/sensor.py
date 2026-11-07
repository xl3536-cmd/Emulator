from typing import Dict, List
from functools import wraps
import threading

from src.models.config import RTDConfig
from src.models.rtd import RTDReadingState, RTDState
from src.sensors.rtd.chain_driver import ChainDriver
from src.sensors.rtd.frame_utils import active_equation, code_to_resistance, resolve_board_widths, sensor_code_map_from_overrides, temperature_to_code


def locked(method):
    @wraps(method)
    def call(self, *args, **kwargs):
        with self.lock:
            return method(self, *args, **kwargs)
    return call


class RTDEmulatorSensor:
    def __init__(self, config: RTDConfig):
        self.lock = threading.RLock()
        self.driver = ChainDriver(
            n_boards=config.board_count,
            invert=config.invert_bits,
            reverse=config.reverse_byte_order,
        )
        self.output_source = "manual"
        self.sensor_sources = {}
        self.apply_config(config)

    @locked
    def apply_config(self, config: RTDConfig) -> None:
        self.config = config
        self.driver.configure(
            n_boards=config.board_count,
            invert=config.invert_bits,
            reverse=config.reverse_byte_order,
            board_widths=resolve_board_widths(config),
        )
        self.restore_config_output()

    @locked
    def set_board_bits(self, board_index: int, bits: List[int]) -> None:
        self.output_source = "manual"
        self.driver.set_board_bits(board_index, bits)
        self.sensor_sources[board_index] = "manual"
        self._push_current_frame()

    @locked
    def restore_config_output(self) -> None:
        override_codes = sensor_code_map_from_overrides(self.config)
        self.sensor_sources = {s.board_index: "override" if s.board_index in override_codes else "manual"
                               for s in self.config.sensors}
        if override_codes:
            for board_index, code in override_codes.items():
                self.driver.set_board_code(board_index, code, apply_inversion=False)
            self.output_source = "override"
        else:
            self.output_source = "manual"
        self._push_current_frame()

    @locked
    def apply_temperature_row(self, values: Dict[str, float]) -> Dict[str, int]:
        codes = {}
        for sensor in self.config.sensors:
            if sensor.sensor_name in values:
                code = temperature_to_code(sensor, values[sensor.sensor_name])
                self.driver.set_board_code(sensor.board_index, code, apply_inversion=False)
                codes[sensor.sensor_name] = code
                self.sensor_sources[sensor.board_index] = "schedule"
        self.output_source = "schedule"
        self._push_current_frame()
        if self.driver.hardware_error:
            raise RuntimeError(f"RTD frame write failed: {self.driver.hardware_error}")
        return codes

    @locked
    def _push_current_frame(self) -> None:
        frame = [0] * self.config.board_count
        for sensor in self.config.sensors:
            position_index = sensor.position - 1
            if not (0 <= sensor.board_index < len(self.driver.board_bits)):
                continue
            if not (0 <= position_index < len(frame)):
                continue
            frame[position_index] = self.driver.encode_board(sensor.board_index)
        self.driver.transmit_frame(frame)

    @locked
    def snapshot(self) -> RTDState:
        readings = []
        for sensor in self.config.sensors:
            # Logical ladder code and transmitted byte are separate: inversion
            # belongs to the hardware transport, never to the calibration fit.
            bits = self.driver.board_bits[sensor.board_index]
            code = sum((1 << i) for i, bit in enumerate(bits) if bit)
            resistance = code_to_resistance(sensor, code)
            a, b = active_equation(sensor)
            readings.append(RTDReadingState(
                sensor_name=sensor.sensor_name, name=sensor.name or sensor.sensor_name, board_index=sensor.board_index,
                position=sensor.position, bit_width=sensor.bit_width,
                code=code, wire_code=self.driver.encode_board(sensor.board_index),
                resistance_ohms=resistance, estimated_temperature_c=a * resistance + b,
                output_source=self.sensor_sources.get(sensor.board_index, "manual"),
            ))
        return RTDState(
            board_count=self.config.board_count,
            invert_bits=self.config.invert_bits,
            reverse_byte_order=self.config.reverse_byte_order,
            hardware_available=self.driver.hardware_available,
            hardware_error=self.driver.hardware_error,
            output_source=self.output_source,
            board_bits=self.driver.board_bits,
            frame_bytes=self.driver.get_frame_bytes(),
            sensors=readings,
        )

    @locked
    def close(self) -> None:
        self.driver.close()
