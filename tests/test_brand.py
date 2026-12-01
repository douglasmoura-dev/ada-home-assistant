"""Brand images for home-assistant/brands (custom_integrations/ada): square PNGs with transparent background, at the sizes the brands repo asks."""
from pathlib import Path

import pytest
from PIL import Image

BRAND = Path(__file__).resolve().parents[1] / "brand"


@pytest.mark.parametrize("name, size", [("icon.png", 256), ("icon@2x.png", 512), ("logo.png", 256), ("logo@2x.png", 512)])
def test_brand_image(name, size):
    im = Image.open(BRAND / name)
    assert im.format == "PNG" and im.mode == "RGBA" and im.size == (size, size)
    assert im.getpixel((0, 0))[3] == 0  # transparent background
    left, top, right, bottom = im.getbbox()
    assert max(right - left, bottom - top) >= size * 0.95  # trimmed: the drawing fills the square
