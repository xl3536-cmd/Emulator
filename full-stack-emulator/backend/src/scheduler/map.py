"""Offline entry point: python -m src.scheduler.map SOURCE.yaml RECORDING.csv [--run ACCEL.yaml]."""
import argparse
from dataclasses import asdict
import json
from pathlib import Path

from .conformance import check_cases
from .csv_timeline import load_timeline
from .step_mapper import build_step_map
from .testfile import load_procedure, select_run_procedure


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("csv", type=Path)
    parser.add_argument("--run", type=Path)
    args = parser.parse_args()
    source = load_procedure(args.source.read_text(encoding="utf-8-sig"), args.source.name)
    run = select_run_procedure(source, args.run.read_text(encoding="utf-8-sig") if args.run else None, args.run.name if args.run else None)
    timeline = load_timeline(args.csv.read_text(encoding="utf-8-sig"))
    mapping = build_step_map(source, timeline)
    print(json.dumps({"gate": check_cases(), "factor": run.factor, "rows": len(timeline.rows),
                      "segments": [asdict(s) for s in mapping.segments], "warnings": mapping.warnings}, ensure_ascii=True, indent=2))


if __name__ == "__main__":
    main()
