"""Remove only Origin's symmetric white export margin; never rescale artwork."""

from __future__ import annotations

import argparse
from pathlib import Path

from PIL import Image, ImageStat


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("png", type=Path)
    parser.add_argument("--width", type=int, required=True)
    parser.add_argument("--height", type=int, required=True)
    return parser.parse_args()


def is_near_white(image: Image.Image) -> bool:
    rgb = image.convert("RGB")
    stat = ImageStat.Stat(rgb)
    return all(mean >= 250 for mean in stat.mean) and all(
        extrema[0] >= 245 for extrema in stat.extrema
    )


def normalize_png(png: Path | str, width: int, height: int) -> None:
    """Crop only verified symmetric white margins to the requested canvas."""

    png = Path(png).resolve()
    with Image.open(png) as source:
        source.load()
        if source.size == (width, height):
            return
        source_width, source_height = source.size
        if source_width != width or source_height < height:
            raise ValueError(
                f"Cannot normalize {source_width}x{source_height} to "
                f"{width}x{height} without rescaling"
            )
        excess = source_height - height
        top = excess // 2
        bottom = excess - top
        top_band = source.crop((0, 0, source_width, top)) if top else None
        bottom_band = (
            source.crop(
                (0, source_height - bottom, source_width, source_height)
            )
            if bottom
            else None
        )
        if (top_band and not is_near_white(top_band)) or (
            bottom_band and not is_near_white(bottom_band)
        ):
            raise ValueError(
                "Origin export margin is not uniformly white; refusing to crop artwork"
            )
        cropped = source.crop(
            (0, top, source_width, source_height - bottom)
        ).copy()
    cropped.save(png, format="PNG")


def main() -> int:
    args = parse_args()
    normalize_png(args.png, args.width, args.height)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
