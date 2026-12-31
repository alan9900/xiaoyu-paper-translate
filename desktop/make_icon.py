"""Package the web app icon into a multi-resolution Windows ICO."""

from pathlib import Path

from PIL import Image


def main():
    root = Path(__file__).resolve().parents[1]
    with Image.open(root / "web" / "xiaoyu.png") as icon:
        if icon.width != icon.height or icon.width < 256:
            raise ValueError("Expected a square PNG of at least 256 × 256 pixels")
        icon.save(root / "desktop" / "xiaoyu.ico", sizes=[(s, s) for s in (16, 24, 32, 48, 64, 128, 256)])


if __name__ == "__main__":
    main()
