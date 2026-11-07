from contextlib import contextmanager
from threading import RLock
from typing import Dict, List, Optional, Tuple

from src.models.valves import DetectorState, I2CMuxConfig, RelayDetectorConfig
from src.utils.logging import get_logger

logger = get_logger(__name__)
SMBUS_BACKEND = None

try:
    from smbus2 import SMBus  # type: ignore
    SMBUS_BACKEND = "smbus2"
except Exception:  # pragma: no cover
    try:
        from smbus import SMBus  # type: ignore
        SMBUS_BACKEND = "smbus"
    except Exception:  # pragma: no cover
        SMBus = None

try:
    import SM16relind  # type: ignore
except Exception:  # pragma: no cover
    SM16relind = None


IODIRA = 0x00
IODIRB = 0x01
GPPUA = 0x0C
GPPUB = 0x0D
GPIOA = 0x12
GPIOB = 0x13

# Selection and the complete downstream transaction must share one lock.
# This serializes adapter instances and FastAPI/runtime threads in this process.
_RELAY_I2C_LOCK = RLock()


class BallValveRelayHardwareAdapter:
    def __init__(
        self,
        relay_detectors: Optional[List[RelayDetectorConfig]] = None,
        relay_output_i2c_bus: int = 1,
        i2c_mux: Optional[I2CMuxConfig] = None,
    ):
        self.detector_configs: Dict[int, RelayDetectorConfig] = {}
        self.implicit_detector_configs: Dict[int, RelayDetectorConfig] = {}
        self.detector_buses: Dict[int, object] = {}
        self.detector_initialized: set[Tuple[int, int]] = set()
        self.detector_last_words: Dict[int, int] = {}
        self.detector_errors: Dict[int, str] = {}
        self.detector_available: Dict[int, bool] = {}
        self.relay_output_i2c_bus = relay_output_i2c_bus
        self.i2c_mux = I2CMuxConfig()
        self.relay_boards: Dict[int, object] = {}
        self.relay_board_errors: Dict[int, str] = {}
        self.relay_states: Dict[Tuple[int, int], bool] = {}
        self.apply_config(relay_detectors or [], relay_output_i2c_bus, i2c_mux)

    def apply_config(
        self,
        relay_detectors: List[RelayDetectorConfig],
        relay_output_i2c_bus: int,
        i2c_mux: Optional[I2CMuxConfig] = None,
    ) -> None:
        with _RELAY_I2C_LOCK:
            mux = (i2c_mux or I2CMuxConfig()).model_copy(deep=True)
            detectors = {item.i2c_address: item.model_copy(deep=True) for item in relay_detectors}
            mux_changed = self.i2c_mux != mux
            if mux_changed or self.detector_configs != detectors:
                # Reapply direction/pull-up settings after edits, including bus changes.
                self.detector_initialized.clear()
                self.detector_last_words.clear()
                self.detector_errors.clear()
                self.detector_available.clear()
            if mux_changed or self.relay_output_i2c_bus != relay_output_i2c_bus:
                self.relay_boards.clear()
                self.relay_board_errors.clear()
                self.relay_states.clear()
            self.detector_configs = detectors
            self.implicit_detector_configs.clear()
            self.relay_output_i2c_bus = relay_output_i2c_bus
            self.i2c_mux = mux

    def _resolve_detector_config(self, i2c_address: Optional[int]) -> Optional[RelayDetectorConfig]:
        if i2c_address is None:
            return None
        if i2c_address in self.detector_configs:
            return self.detector_configs[i2c_address]
        if i2c_address not in self.implicit_detector_configs:
            self.implicit_detector_configs[i2c_address] = RelayDetectorConfig(i2c_address=i2c_address)
        return self.implicit_detector_configs[i2c_address]

    def _get_bus(self, i2c_bus: int):
        if SMBus is None:
            raise RuntimeError("SMBus library not available")
        if i2c_bus not in self.detector_buses:
            # Open failures are caught by the transaction's caller.
            self.detector_buses[i2c_bus] = SMBus(i2c_bus)
        return self.detector_buses[i2c_bus]

    @contextmanager
    def _transaction(self, i2c_bus: int, channel: int, require_bus: bool = True):
        with _RELAY_I2C_LOCK:
            bus = self._get_bus(i2c_bus) if require_bus or self.i2c_mux.enabled else None
            if self.i2c_mux.enabled:
                try:
                    # One bit only: overlapping device addresses remain isolated.
                    # Always select, even for a cached board or initialized detector.
                    bus.write_byte(self.i2c_mux.i2c_address, 1 << channel)
                except Exception as exc:
                    raise RuntimeError(
                        f"I2C mux 0x{self.i2c_mux.i2c_address:02X}, bus {i2c_bus}, "
                        f"channel {channel}: {exc}"
                    ) from exc
            yield bus

    def _init_detector(self, config: RelayDetectorConfig, bus) -> None:
        key = (config.i2c_bus, config.i2c_address)
        if key in self.detector_initialized:
            return
        bus.write_byte_data(config.i2c_address, IODIRA, 0xFF)
        bus.write_byte_data(config.i2c_address, IODIRB, 0xFF)
        pullups = 0xFF if config.use_internal_pullups else 0x00
        bus.write_byte_data(config.i2c_address, GPPUA, pullups)
        bus.write_byte_data(config.i2c_address, GPPUB, pullups)
        self.detector_initialized.add(key)

    def _read_word(self, config: RelayDetectorConfig) -> Optional[int]:
        if not config.enabled:
            self.detector_errors[config.i2c_address] = "Detector disabled"
            self.detector_available[config.i2c_address] = False
            self.detector_last_words.pop(config.i2c_address, None)
            return None
        try:
            with self._transaction(config.i2c_bus, self.i2c_mux.detector_channel) as bus:
                self._init_detector(config, bus)
                gpio_a = bus.read_byte_data(config.i2c_address, GPIOA)
                gpio_b = bus.read_byte_data(config.i2c_address, GPIOB)
                word = gpio_a | (gpio_b << 8)
                self.detector_last_words[config.i2c_address] = word
                self.detector_errors.pop(config.i2c_address, None)
                self.detector_available[config.i2c_address] = True
                return word
        except Exception as exc:
            self.detector_initialized.discard((config.i2c_bus, config.i2c_address))
            self.detector_last_words.pop(config.i2c_address, None)
            self.detector_errors[config.i2c_address] = str(exc)
            self.detector_available[config.i2c_address] = False
            logger.warning(
                "Failed to access relay detector bus=%s addr=%s: %s",
                config.i2c_bus, hex(config.i2c_address), exc,
            )
            return None

    def poll_detectors(self) -> None:
        """Refresh every configured board, even when no valve references it."""
        with _RELAY_I2C_LOCK:
            configs = {**self.implicit_detector_configs, **self.detector_configs}
            for config in configs.values():
                self._read_word(config)

    def read_detector_channel(
        self, i2c_address: Optional[int], channel: int, *, refresh: bool = True,
    ) -> Optional[bool]:
        with _RELAY_I2C_LOCK:
            config = self._resolve_detector_config(i2c_address)
            if config is None:
                return None
            # The manager consumes one sample per board per tick. Direct callers
            # can still request a fresh read (the default).
            if refresh or i2c_address not in self.detector_available:
                word = self._read_word(config)
            else:
                word = self.detector_last_words.get(i2c_address)
            if word is None:
                return None
            raw = (word >> (channel - 1)) & 1
            return bool((1 - raw) if config.active_low else raw)

    def has_detector(self, i2c_address: Optional[int]) -> bool:
        with _RELAY_I2C_LOCK:
            config = self._resolve_detector_config(i2c_address)
            if config is None or not config.enabled:
                return False
            if i2c_address not in self.detector_available:
                self._read_word(config)
            return self.detector_available.get(i2c_address, False)

    def get_detector_error(self, i2c_address: Optional[int]) -> Optional[str]:
        with _RELAY_I2C_LOCK:
            if i2c_address is None:
                return "Relay detector address not configured"
            return self.detector_errors.get(i2c_address)

    def _get_relay_board(self, stack: int):
        """Caller holds the feedback transaction, including during construction."""
        if SM16relind is None:
            raise RuntimeError("SM16relind library not available")
        if stack not in self.relay_boards:
            self.relay_boards[stack] = SM16relind.SM16relind(
                stack=stack, i2c=self.relay_output_i2c_bus,
            )
        return self.relay_boards[stack]

    def has_feedback_stack(self, stack: int) -> bool:
        with _RELAY_I2C_LOCK:
            try:
                with self._transaction(
                    self.relay_output_i2c_bus, self.i2c_mux.feedback_channel, require_bus=False,
                ):
                    self._get_relay_board(stack)
                    # A failed write remains an error until an actual write succeeds.
                    return stack not in self.relay_board_errors
            except Exception as exc:
                self.relay_board_errors[stack] = str(exc)
                logger.warning("Failed to access relay feedback stack=%s: %s", stack, exc)
                return False

    def get_feedback_stack_error(self, stack: int) -> Optional[str]:
        with _RELAY_I2C_LOCK:
            if stack not in self.relay_boards and stack not in self.relay_board_errors:
                self.has_feedback_stack(stack)
            return self.relay_board_errors.get(stack)

    def write_feedback_relay(self, stack: int, channel: int, state: bool) -> bool:
        with _RELAY_I2C_LOCK:
            try:
                with self._transaction(
                    self.relay_output_i2c_bus, self.i2c_mux.feedback_channel, require_bus=False,
                ):
                    board = self._get_relay_board(stack)
                    board.set(channel, int(state))
                    self.relay_states[(stack, channel)] = bool(state)
                    self.relay_board_errors.pop(stack, None)
                    return True
            except Exception as exc:
                self.relay_board_errors[stack] = str(exc)
                logger.warning(
                    "Failed to write relay feedback stack=%s channel=%s: %s", stack, channel, exc,
                )
                return False

    def snapshot_detectors(self) -> List[DetectorState]:
        with _RELAY_I2C_LOCK:
            configs = {**self.implicit_detector_configs, **self.detector_configs}
            return [
                DetectorState(
                    **config.model_dump(),
                    available=self.detector_available.get(address, False),
                    last_word=self.detector_last_words.get(address),
                    error=self.detector_errors.get(address),
                )
                for address, config in sorted(configs.items())
            ]

    def cleanup(self) -> None:
        with _RELAY_I2C_LOCK:
            for (stack, channel), is_on in list(self.relay_states.items()):
                if is_on:
                    self.write_feedback_relay(stack, channel, False)
            for bus in self.detector_buses.values():
                try:
                    bus.close()
                except Exception:
                    pass
            self.detector_buses.clear()
            self.detector_initialized.clear()
            self.detector_available.clear()
            self.detector_last_words.clear()
            self.relay_boards.clear()
