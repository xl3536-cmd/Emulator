from pydantic import BaseModel, Field


class SchedulePayload(BaseModel):
    source_filename: str = Field(min_length=1, max_length=255)
    source_yaml: str = Field(min_length=1, max_length=1024 * 1024)
    csv_filename: str = Field(default="recording.csv", max_length=255)
    csv_text: str = Field(min_length=1, max_length=32 * 1024 * 1024)
    run_filename: str | None = Field(default=None, max_length=255)
    run_yaml: str | None = Field(default=None, max_length=1024 * 1024)
    excluded_rtd: list[str] = Field(default_factory=list, max_length=200)
    legacy_identity: bool = False
    preserve_mocker_faults: bool = False
    reset_mocker: bool = False
