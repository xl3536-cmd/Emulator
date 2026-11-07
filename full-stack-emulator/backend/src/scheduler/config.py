"""Defaults live here; environment is read only when constructing settings."""
from dataclasses import dataclass
import os
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    base_url: str = "http://localhost:8001"
    feed_poll_s: float = 1.0
    feed_timeout_s: float = 2.0
    feed_backoff_max_s: float = 5.0
    unreachable_after_s: float = 5.0
    library_path: Path = Path.home() / "controller-test-library"
    time_column: str = "Timestamp"
    row_interval_s: float = 60.0
    row_tolerance_s: float = 2.0
    lead_in_warn_rows: int = 5
    hold_grace_s: float = 60.0
    action_hold_limit_s: float = 300.0
    log_dir: Path = Path.home() / "emulator-sync-logs"
    mocker_url: str = "http://127.0.0.1:8090"
    mocker_families: tuple = ("arctic", "climate_master", "cm_circulation")
    tap_poll_s: float = 0.25
    max_upload_bytes: int = 32 * 1024 * 1024

    @classmethod
    def from_env(cls):
        return cls(
            base_url=os.getenv("CONTROLLER_BASE_URL", cls.base_url).rstrip("/"),
            library_path=Path(os.getenv("LIBRARY_PATH", str(cls.library_path))).expanduser(),
            time_column=os.getenv("CSV_TIME_COLUMN", cls.time_column),
            log_dir=Path(os.getenv("SYNC_LOG_DIR", str(cls.log_dir))).expanduser(),
            mocker_url=os.getenv("MOCKER_BASE_URL", cls.mocker_url).rstrip("/"),
            mocker_families=tuple(filter(None, (s.strip() for s in os.getenv(
                "MOCKER_FAMILIES", ",".join(cls.mocker_families)).split(",")))),
        )
