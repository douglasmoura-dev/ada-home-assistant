"""Brand images for home-assistant/brands (custom_integrations/ada): square PNGs with transparent background, at the sizes the brands repo asks."""
import unittest
from pathlib import Path

from PIL import Image

BRAND = Path(__file__).resolve().parents[1] / "brand"
SIZES = {"icon.png": 256, "icon@2x.png": 512, "logo.png": 256, "logo@2x.png": 512}


class BrandTest(unittest.TestCase):
    def test_brand_images(self):
        for name, size in SIZES.items():
            with self.subTest(name=name), Image.open(BRAND / name) as im:
                self.assertEqual((im.format, im.mode, im.size), ("PNG", "RGBA", (size, size)))
                self.assertEqual(im.getpixel((0, 0))[3], 0)  # transparent background
                left, top, right, bottom = im.getbbox()
                self.assertGreaterEqual(max(right - left, bottom - top), size * 0.95)  # trimmed: the drawing fills the square


if __name__ == "__main__":
    unittest.main()
