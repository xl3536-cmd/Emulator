from typing import List, Literal, Optional

from pydantic import BaseModel, Field, model_validator


class RTDSensorConfig(BaseModel):
    sensor_name: str
    name: str = ""
    board_index: int = Field(ge=0, le=199)
    position: int = Field(default=1, ge=1, le=200)
    bit_width: Literal[5, 8] = 5
    logical_stack: Optional[int] = Field(default=None, ge=0)
    logical_channel: Optional[int] = Field(default=None, ge=1)
    min_res_ohms: float = 95.0
    max_res_ohms: float = 150.0
    temp_min_c: float = -10.0
    temp_max_c: float = 80.0
    res_step_ohms: float = Field(default=2.0, gt=0.0)
    use_custom_equation: bool = False
    custom_equation_a: Optional[float] = None
    custom_equation_b: Optional[float] = None
    output_temp_c: Optional[float] = None

    @model_validator(mode="after")
    def validate_ranges(self):
        if self.max_res_ohms < self.min_res_ohms:
            raise ValueError(f"{self.sensor_name}: max_res_ohms must be greater than or equal to min_res_ohms")
        if self.temp_max_c == self.temp_min_c:
            raise ValueError(f"{self.sensor_name}: temp_max_c must differ from temp_min_c")
        return self


class RTDConfig(BaseModel):
    board_count: int = Field(default=24, ge=1, le=200)
    invert_bits: bool = False
    reverse_byte_order: bool = True
    sensors: List[RTDSensorConfig]

    @model_validator(mode="after")
    def validate_sensor_layout(self):
        used_positions = {}
        used_board_indexes = {}

        for sensor in self.sensors:
            if sensor.position in used_positions:
                other = used_positions[sensor.position]
                raise ValueError(
                    f"RTD positions must be unique. {other} and {sensor.sensor_name} both use position {sensor.position}."
                )
            used_positions[sensor.position] = sensor.sensor_name

            if sensor.board_index in used_board_indexes:
                other = used_board_indexes[sensor.board_index]
                raise ValueError(
                    f"RTD board_index values must be unique. {other} and {sensor.sensor_name} both use board_index {sensor.board_index}."
                )
            used_board_indexes[sensor.board_index] = sensor.sensor_name

        highest_board_index = max((sensor.board_index for sensor in self.sensors), default=-1)
        highest_position = max((sensor.position for sensor in self.sensors), default=0)
        self.board_count = max(self.board_count, highest_board_index + 1, highest_position)
        return self


class RTDReadingState(BaseModel):
    sensor_name: str
    name: str = ""
    board_index: int
    position: int
    bit_width: int
    code: int
    wire_code: int
    resistance_ohms: float
    estimated_temperature_c: float
    output_source: Literal["manual", "override", "schedule"]


class RTDState(BaseModel):
    board_count: int
    invert_bits: bool
    reverse_byte_order: bool
    hardware_available: bool
    hardware_error: Optional[str] = None
    output_source: Literal["manual", "schedule", "override"] = "manual"
    board_bits: List[List[int]]
    frame_bytes: List[int]
    sensors: List[RTDReadingState] = Field(default_factory=list)
