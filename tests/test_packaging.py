import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent))

from PIL import Image  # noqa: E402

from astrbot_plugin_jmcomic.services.packaging import PackagingService  # noqa: E402


class FakeCatalog:
    @staticmethod
    def photo_position(photo, index, folder=None, album_dir=None):
        return index


def make_service():
    return PackagingService(SimpleNamespace(), FakeCatalog())


def make_image(path, color):
    Image.new("RGB", (12, 12), color).save(path, "JPEG")
    return path


class PackagingTest(unittest.TestCase):
    def test_build_pdf_creates_pdf(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            first = make_image(root / "00001.jpg", (255, 0, 0))
            second = make_image(root / "00002.jpg", (0, 255, 0))
            pdf = root / "out.pdf"

            result = make_service().build_pdf(
                [first, second], pdf, metadata={"title": "测试"}
            )

            self.assertEqual(result, pdf)
            self.assertTrue(pdf.is_file())
            self.assertGreater(pdf.stat().st_size, 500)
            self.assertTrue(pdf.read_bytes().startswith(b"%PDF"))

    def test_build_pdf_with_cover_leaves_no_temp_cover(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            image = make_image(root / "00001.jpg", (0, 0, 255))
            pdf = root / "cover.pdf"

            result = make_service().build_pdf(
                [image], pdf, cover_text="测试封面"
            )

            self.assertEqual(result, pdf)
            self.assertTrue(pdf.is_file())
            self.assertFalse((root / "cover_cover.jpg").exists())

    def test_build_zip_keeps_directories_and_info(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            first = make_image(root / "00001.jpg", (255, 0, 0))
            second = make_image(root / "00002.jpg", (0, 255, 0))
            zip_path = root / "out.zip"

            result = make_service().build_zip(
                [
                    ([first], "P1_第1话"),
                    ([second], "P2_第2话"),
                ],
                zip_path,
                info_text="漫画信息",
            )

            self.assertEqual(result, zip_path)
            with zipfile.ZipFile(zip_path) as archive:
                names = set(archive.namelist())
                self.assertIn("P1_第1话/00001.jpg", names)
                self.assertIn("P2_第2话/00002.jpg", names)
                self.assertIn("漫画信息.txt", names)
                self.assertEqual(
                    archive.read("漫画信息.txt").decode("utf-8"), "漫画信息"
                )
                self.assertEqual(
                    archive.read("P1_第1话/00001.jpg"), first.read_bytes()
                )

    def test_build_zip_without_images_returns_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            zip_path = Path(tmp) / "empty.zip"
            self.assertIsNone(
                make_service().build_zip([([], "P1")], zip_path)
            )
            self.assertFalse(zip_path.exists())


class PackagingNameTest(unittest.TestCase):
    def _unit(self, index, partial=False, start=1, end=10, photo_id=None):
        return SimpleNamespace(
            photo=SimpleNamespace(photo_id=str(photo_id or index)),
            index=index,
            partial=partial,
            start=start,
            end=end,
        )

    def test_single_chapter_partial_stem(self):
        service = make_service()
        unit = self._unit(5, partial=True, start=1, end=10)

        stem = service.file_stem_for_entries(
            [(unit, None, [])], "123", "标题"
        )

        self.assertEqual(stem, "JM123_P005_p001-010")

    def test_consecutive_group_stem(self):
        service = make_service()
        entries = [
            (self._unit(index), None, []) for index in (1, 2, 3)
        ]

        stem = service.file_stem_for_entries(entries, "123", "标题")

        self.assertEqual(stem, "JM123_P001-P003")

    def test_non_consecutive_group_stem(self):
        service = make_service()
        entries = [
            (self._unit(index), None, []) for index in (1, 3, 5)
        ]

        stem = service.file_stem_for_entries(entries, "123", "标题")

        self.assertEqual(stem, "JM123_P001,P003,P005")

    def test_zip_arc_dir_marks_partial(self):
        service = make_service()
        unit = self._unit(5, partial=True, start=201, end=400, photo_id=77)

        self.assertEqual(
            service.zip_arc_dir(unit, None, multi=False),
            "P77_第5话_p201-400",
        )


if __name__ == "__main__":
    unittest.main()
