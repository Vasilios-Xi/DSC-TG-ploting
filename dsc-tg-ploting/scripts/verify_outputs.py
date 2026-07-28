"""Verify Origin DSC–TG OPJU and PNG deliverables."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from PIL import Image


def verify_output_directory(output_directory: Path | str) -> dict[str, object]:
    """Verify matching editable OPJU files and 1800×1377 PNG previews."""

    output = Path(output_directory).resolve()
    if not output.is_dir():
        raise ValueError(f"Output directory does not exist: {output}")

    pngs = sorted(output.glob("*_DSC-TG.png"))
    opjus = sorted(output.glob("*_DSC-TG.opju"))
    if not pngs:
        raise ValueError(f"No *_DSC-TG.png files found in {output}")
    if {path.stem for path in pngs} != {path.stem for path in opjus}:
        raise ValueError("PNG and OPJU stems do not match.")

    verified: list[dict[str, object]] = []
    for png in pngs:
        opju = output / f"{png.stem}.opju"
        if opju.stat().st_size < 1024:
            raise ValueError(f"Implausibly small OPJU: {opju}")
        if png.stat().st_size < 1024:
            raise ValueError(f"Implausibly small PNG: {png}")
        with Image.open(png) as image:
            image.verify()
        with Image.open(png) as image:
            size = image.size
            mode = image.mode
        if size != (1800, 1377):
            raise ValueError(f"Expected 1800x1377 PNG, got {size}: {png}")
        verified.append(
            {
                "stem": png.stem,
                "opju_bytes": opju.stat().st_size,
                "png_bytes": png.stat().st_size,
                "png_size": list(size),
                "png_mode": mode,
            }
        )
    return {"status": "ok", "files": verified}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("output_directory", type=Path)
    args = parser.parse_args()
    result = verify_output_directory(args.output_directory)
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
