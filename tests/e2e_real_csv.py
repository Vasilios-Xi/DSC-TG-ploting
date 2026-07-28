"""Run the complete application workflow against real DSC/TG CSV data."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
SKILL_SCRIPTS = PROJECT_ROOT / "dsc-tg-ploting" / "scripts"
for path in (PROJECT_ROOT, SKILL_SCRIPTS):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from dsc_tg_app.core import run_dsc_tg_job


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("input", type=Path)
    parser.add_argument("output_directory", type=Path)
    parser.add_argument("--baseline-from-c", type=float)
    parser.add_argument("--baseline-to-c", type=float)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    result = run_dsc_tg_job(
        args.input,
        args.output_directory,
        baseline_from_c=args.baseline_from_c,
        baseline_to_c=args.baseline_to_c,
        overwrite=True,
        progress=lambda message: print(message, flush=True),
    )
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
