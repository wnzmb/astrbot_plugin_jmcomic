import io
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent))

from PIL import Image  # noqa: E402

from astrbot_plugin_jmcomic.services.text_image import TextImageRenderer  # noqa: E402


def make_renderer(**overrides):
    settings = SimpleNamespace(output_image=True, output_image_font="")
    for key, value in overrides.items():
        setattr(settings, key, value)
    return TextImageRenderer(settings)


class TextImageRendererTest(unittest.TestCase):
    def test_disabled_returns_none(self):
        renderer = make_renderer(output_image=False)
        self.assertIsNone(renderer.render("测试"))

    def test_renders_png_with_expected_width(self):
        renderer = make_renderer()
        images = renderer.render("测试标题\n第二行内容")
        if not images:
            self.skipTest("没有可用的 CJK 字体")

        self.assertEqual(len(images), 1)
        self.assertTrue(images[0].startswith(b"\x89PNG"))
        with Image.open(io.BytesIO(images[0])) as image:
            self.assertEqual(image.width, TextImageRenderer.WIDTH)
            self.assertGreater(image.height, 0)

    def test_long_text_splits_into_limited_pages(self):
        renderer = make_renderer()
        text = "\n".join(f"第{i}行内容" for i in range(400))
        images = renderer.render(text)
        if not images:
            self.skipTest("没有可用的 CJK 字体")

        self.assertLessEqual(len(images), TextImageRenderer.MAX_IMAGES)
        for png in images:
            with Image.open(io.BytesIO(png)) as image:
                self.assertLessEqual(
                    image.height,
                    TextImageRenderer.MAX_HEIGHT + TextImageRenderer.PADDING * 2,
                )

    def test_missing_font_returns_none(self):
        renderer = make_renderer()
        renderer._font_candidates = lambda: iter(())
        renderer._font_checked = False
        renderer._font = None

        self.assertIsNone(renderer.render("测试"))

    def test_symbols_are_replaced_without_crashing(self):
        renderer = make_renderer()
        images = renderer.render("🔍 ⭐ 📁 ✅ ⚠️ ❌")
        if not images:
            self.skipTest("没有可用的 CJK 字体")
        self.assertTrue(images[0].startswith(b"\x89PNG"))


if __name__ == "__main__":
    unittest.main()
