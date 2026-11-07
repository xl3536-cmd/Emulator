from datetime import datetime, timezone
import json
from pathlib import Path
import re
import time


class SyncLog:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.path = None
        self.stream = None

    def open(self, run_id, loaded_text, procedure_text):
        self.close()
        self.directory.mkdir(parents=True, exist_ok=True)
        safe = re.sub(r"[^a-zA-Z0-9_.-]", "_", run_id)[:160]
        self.path = self.directory / f"{safe}.jsonl"
        self.stream = self.path.open("a", encoding="utf-8")
        (self.directory / f"{safe}.loaded.yaml").write_text(loaded_text, encoding="utf-8")
        (self.directory / f"{safe}.procedure.yaml").write_text(procedure_text or "", encoding="utf-8")

    def write(self, entry):
        if self.stream:
            record = {"t_mono": time.monotonic(), "t_wall": datetime.now(timezone.utc).isoformat(), **entry}
            self.stream.write(json.dumps(record, ensure_ascii=False, allow_nan=False) + "\n")
            self.stream.flush()

    def close(self):
        if self.stream:
            self.stream.close()
            self.stream = None
