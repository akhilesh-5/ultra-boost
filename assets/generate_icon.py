"""Generate the multi-resolution speaker + soundwave icon for Ultra Boost."""

import os
from PIL import Image, ImageDraw

OUT_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ultra_boost.ico")


def generate_icon(output_path: str = OUT_PATH) -> None:
    """Render a 256x256 icon and save a multi-size Windows .ico bundle."""
    size = 256
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    pad = 16
    draw.rounded_rectangle(
        [pad, pad, size - pad, size - pad],
        radius=56,
        fill=(22, 25, 34, 255),
        outline=(16, 185, 129, 255),
        width=8,
    )

    # Acoustic speaker cone silhouette (centered cleanly)
    draw.rounded_rectangle([54, 102, 90, 154], radius=6, fill=(56, 189, 248, 255))
    draw.polygon(
        [(84, 102), (134, 66), (134, 190), (84, 154)],
        fill=(56, 189, 248, 255),
    )

    # Crisp dual soundwave arcs
    draw.arc([120, 86, 174, 170], start=-52, end=52, fill=(16, 185, 129, 255), width=12)
    draw.arc([136, 62, 206, 194], start=-54, end=54, fill=(52, 211, 153, 255), width=12)

    img.save(
        output_path,
        format="ICO",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )


if __name__ == "__main__":
    generate_icon()
    print(f"Generated {OUT_PATH}")
