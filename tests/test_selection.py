import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent))

from astrbot_plugin_jmcomic.core.models import PageUnit  # noqa: E402
from astrbot_plugin_jmcomic.services.selection import SelectionService  # noqa: E402


class SelectionTest(unittest.TestCase):
    def setUp(self):
        self.service = SelectionService(None, None, None)
        self.chapters = [object() for _ in range(10)]

    def test_parse_download_args(self):
        self.assertEqual(
            self.service.parse_download_args(["jm", "123", "-latest", "5"]),
            ("123", "latest:5"),
        )
        self.assertEqual(
            self.service.parse_download_args(["jm", "123", "-c", "31-40"]),
            ("123", "31-40"),
        )
        with self.assertRaises(ValueError):
            self.service.parse_download_args(
                ["jm", "123", "-c", "1-3", "-latest", "2"]
            )
        with self.assertRaises(ValueError):
            self.service.parse_download_args(["jm", "123", "-latest", "0"])

    def test_parse_download_items_binds_options_per_group(self):
        parse = self.service.parse_download_items

        self.assertEqual(
            parse(["jm", "111,222", "-c", "1-2"]), [("111,222", "1-2")]
        )
        self.assertEqual(
            parse(["jm", "111", "-c", "1", "222", "-c", "2"]),
            [("111", "1"), ("222", "2")],
        )
        self.assertEqual(
            parse(["jm", "111", "-c", "1", "222"]),
            [("111", "1"), ("222", None)],
        )
        self.assertEqual(parse(["jm", "111", "222"]), [("111,222", None)])
        self.assertEqual(
            parse(["jm", "111", "-latest", "2"]), [("111", "latest:2")]
        )
        self.assertEqual(parse(["jm"]), [])
        for bad in (
            ["jm", "-c", "1"],
            ["jm", "111", "-c"],
            ["jm", "111", "-c", "1", "-latest", "2"],
            ["jm", "111", "-bad"],
        ):
            with self.assertRaises(ValueError):
                parse(bad)

    def test_parse_download_args_keeps_single_group_compat(self):
        self.assertEqual(
            self.service.parse_download_args(["jm", "123", "-latest", "5"]),
            ("123", "latest:5"),
        )
        self.assertEqual(
            self.service.parse_download_args(["jm", "111,222", "-c", "1"]),
            ("111,222", "1"),
        )
        self.assertEqual(
            self.service.parse_download_args(["jm", "111", "222"]),
            ("111,222", None),
        )
        with self.assertRaises(ValueError):
            self.service.parse_download_args(
                ["jm", "111", "-c", "1", "222", "-c", "2"]
            )
    def test_normalize_target(self):
        self.assertEqual(self.service.normalize_target("JM123"), ("", "123"))
        self.assertEqual(self.service.normalize_target("a123"), ("a", "123"))
        self.assertEqual(self.service.normalize_target("p123"), ("p", "123"))
        self.assertEqual(self.service.normalize_target("-1"), ("", "-1"))

    def test_split_targets_accepts_both_commas(self):
        # BUG-029：中文全角逗号也要能拆分多目标
        self.assertEqual(
            self.service.split_targets("275013，1484418"),
            ["275013", "1484418"],
        )
        self.assertEqual(
            self.service.split_targets("275013,1484418"),
            ["275013", "1484418"],
        )
        self.assertEqual(
            self.service.split_targets(" 1 ,，2， , 3 "),
            ["1", "2", "3"],
        )
        self.assertEqual(
            self.service.split_targets("a1，p2，JM3"),
            ["a1", "p2", "JM3"],
        )
        self.assertEqual(self.service.split_targets(""), [])
        self.assertEqual(self.service.split_targets(None), [])

    def test_page_ranges(self):
        notes = []
        self.assertEqual(self.service.parse_page_range("201-400", notes), (201, 400))
        self.assertEqual(self.service.parse_page_range("201-", notes), (201, None))
        self.assertEqual(self.service.parse_page_range("5", notes), (5, 5))
        self.assertIsNone(self.service.parse_page_range("0", notes))
        self.assertEqual(
            self.service.merge_page_ranges([(1, 5), (6, 10), (20, None)]),
            [(1, 10), (20, None)],
        )

    def test_select_chapters(self):
        selected, invalid, notes = self.service.select_chapters(self.chapters, "2-3")
        self.assertEqual([item[0] for item in selected], [2, 3])
        self.assertEqual(invalid, [])
        self.assertEqual(notes, [])

        selected, _invalid, _notes = self.service.select_chapters(
            self.chapters, "5:1-5,5:10-15"
        )
        self.assertEqual([item[0] for item in selected], [5, 5])
        self.assertEqual(selected[0][2], (1, 5))
        self.assertEqual(selected[1][2], (10, 15))

        selected, invalid, _notes = self.service.select_chapters(
            self.chapters, "latest:3"
        )
        self.assertEqual([item[0] for item in selected], [8, 9, 10])
        self.assertEqual(invalid, [])

        selected, invalid, _notes = self.service.select_chapters(
            self.chapters, "latest:20"
        )
        self.assertEqual([item[0] for item in selected], list(range(1, 11)))
        self.assertEqual(invalid, [])

    def test_pack_units(self):
        units = [
            PageUnit(1, None, 1, 5, 5),
            PageUnit(2, None, 1, 5, 5),
            PageUnit(3, None, 1, 5, 5),
        ]
        groups = self.service.pack_units(units, max_pages=10)
        self.assertEqual([[u.index for u in group] for group in groups], [[1, 2], [3]])
        groups = self.service.pack_units(units, max_units=2)
        self.assertEqual([[u.index for u in group] for group in groups], [[1, 2], [3]])

class FakeChapterCache:
    """只提供 chapter_image_paths 的最小缓存替身。"""

    def __init__(self, count):
        self.count = count

    def chapter_image_paths(self, photo, album_dir=None):
        return [f"{index:05}.jpg" for index in range(1, self.count + 1)]


class PageUnitTotalTest(unittest.TestCase):
    def test_page_range_total_uses_server_page_count(self):
        """页段下载只缓存前缀时，total 仍用服务端总页数，保证文件名带 _p 后缀。"""
        service = SelectionService(
            SimpleNamespace(pdf_page_limit=100), FakeChapterCache(10), None
        )
        photo = SimpleNamespace(
            photo_id="1",
            page_arr=[f"{i:05}.webp" for i in range(1390)],
            page_count=1390,
        )

        units = service.expand_page_units([(1, photo, (1, 10))], None, 100)

        self.assertEqual(len(units), 1)
        self.assertEqual(units[0].total, 1390)

    def test_partial_failure_keeps_suffix_with_page_count_only(self):
        """BUG-042：page_arr 缺失但 page_count 为服务端真值时，仍需标 partial。"""
        service = SelectionService(
            SimpleNamespace(pdf_page_limit=100), FakeChapterCache(48), None
        )
        photo = SimpleNamespace(photo_id="1", page_arr=None, page_count=1390)

        units = service.expand_page_units([(1, photo, (1, 50))], None, 100)

        self.assertEqual(len(units), 1)
        self.assertEqual(units[0].total, 1390)
        self.assertTrue(units[0].partial)
        self.assertEqual((units[0].start, units[0].end), (1, 48))
        self.assertTrue(units[0].partial)

    def test_whole_short_chapter_is_not_partial(self):
        service = SelectionService(
            SimpleNamespace(pdf_page_limit=100), FakeChapterCache(10), None
        )
        photo = SimpleNamespace(
            photo_id="1", page_arr=[f"{i:05}.webp" for i in range(10)], page_count=10
        )

        units = service.expand_page_units([(1, photo, (1, 10))], None, 100)

        self.assertEqual(units[0].total, 10)
        self.assertFalse(units[0].partial)

    def test_total_falls_back_to_cached_count(self):
        service = SelectionService(
            SimpleNamespace(pdf_page_limit=100), FakeChapterCache(10), None
        )
        photo = SimpleNamespace(photo_id="1", page_arr=None, page_count=0)

        units = service.expand_page_units([(1, photo, None)], None, 100)

        self.assertEqual(units[0].total, 10)
        self.assertFalse(units[0].partial)

    def test_clamp_keeps_server_total_for_suffix(self):
        """下载后按实际图片夹取时不能把 total 改小，否则文件名丢 _p 后缀。"""
        photo = SimpleNamespace(photo_id="1")
        unit = PageUnit(1, photo, 1, 10, 1390)

        clamped = SelectionService.clamp_unit_to_images(unit, 10)

        self.assertEqual((clamped.start, clamped.end), (1, 10))
        self.assertEqual(clamped.total, 1390)
        self.assertTrue(clamped.partial)

    def test_clamp_without_server_total(self):
        photo = SimpleNamespace(photo_id="1")
        unit = PageUnit(1, photo, 1, 10, 10)

        clamped = SelectionService.clamp_unit_to_images(unit, 10)

        self.assertEqual(clamped.total, 10)
        self.assertFalse(clamped.partial)


class ResumeExprTest(unittest.TestCase):
    """BUG-049：续传表达式不能丢掉「一张图都没下到」的章节。

    未下载的章节页段是 1..0，`merge_page_ranges` 会把它规范化成空列表，
    旧实现因此跳过整个章节，用户照着提示重跑也补不回来。
    """

    def setUp(self):
        self.service = SelectionService(None, None, None)

    @staticmethod
    def _unit(index, start, end, total):
        return PageUnit(index, SimpleNamespace(photo_id=str(index)), start, end, total)

    def test_empty_chapter_is_kept_as_whole(self):
        self.assertEqual(
            self.service.resume_expr([[self._unit(1, 1, 0, 0)]]), "1"
        )

    def test_mixed_groups_keep_every_chapter(self):
        groups = [[self._unit(1, 1, 0, 0), self._unit(3, 5, 10, 100)]]
        self.assertEqual(self.service.resume_expr(groups), "1,3:005-010")

    def test_page_segment_still_uses_range(self):
        self.assertEqual(
            self.service.resume_expr([[self._unit(3, 5, 10, 100)]]), "3:005-010"
        )


class MissingLeadingPagesTest(unittest.TestCase):
    """BUG-053：部分下载缺前页时，页段必须按源页号标注，不能按现存张数。

    真实案例：`P275013_第31话` 现存 00006.jpg~00019.jpg（14 张），
    服务端 page_count=19，旧实现标成 `p001-014` / 第1-14页。
    """

    def _service(self, numbers):
        paths = [f"{number:05}.jpg" for number in numbers]
        cache = SimpleNamespace(
            chapter_image_paths=lambda photo, album_dir=None: paths
        )
        return SelectionService(
            SimpleNamespace(pdf_page_limit=100), cache, None
        )

    @staticmethod
    def _photo(total):
        return SimpleNamespace(
            photo_id="275013",
            page_arr=[f"{i:05}.webp" for i in range(total)],
            page_count=total,
        )

    def test_expand_units_uses_source_page_numbers(self):
        service = self._service(range(6, 20))
        photo = self._photo(19)

        units = service.expand_page_units([(1, photo, None)], None, 100)

        self.assertEqual(len(units), 1)
        self.assertEqual((units[0].start, units[0].end), (6, 19))
        self.assertEqual(units[0].total, 19)
        self.assertTrue(units[0].partial)

    def test_expand_units_respects_requested_page_range(self):
        service = self._service(range(6, 20))
        photo = self._photo(19)

        units = service.expand_page_units([(1, photo, (1, 10))], None, 100)

        self.assertEqual([(u.start, u.end) for u in units], [(6, 10)])

    def test_clamp_unit_to_pages_keeps_source_range(self):
        photo = self._photo(19)
        unit = PageUnit(1, photo, 1, 19, 19)

        clamped = SelectionService.clamp_unit_to_pages(unit, list(range(6, 20)))

        self.assertEqual((clamped.start, clamped.end), (6, 19))
        self.assertEqual(clamped.total, 19)
        self.assertTrue(clamped.partial)

    def test_normalize_ranges_uses_source_pages_and_keeps_count_wording(self):
        service = self._service(range(6, 20))
        photo = self._photo(19)

        result, notes = service.normalize_selected_ranges(
            [(1, photo, (1, 10))], None
        )

        self.assertEqual(result[0][2], (6, 10))
        self.assertEqual(len(notes), 1)
        self.assertIn("只有14页", notes[0])
        self.assertIn("起始页已调整为6", notes[0])

    def test_slice_images_returns_surviving_pages_only(self):
        service = self._service(range(6, 20))
        photo = self._photo(19)
        unit = PageUnit(1, photo, 6, 19, 19)
        images = [f"{n:05}.jpg" for n in range(6, 20)]

        selected = service.slice_images_for_unit(unit, images)

        self.assertEqual(selected, images)

    def test_non_numeric_names_fall_back_to_position(self):
        service = SelectionService(
            SimpleNamespace(pdf_page_limit=100),
            SimpleNamespace(chapter_image_paths=lambda p, d=None: ["a.jpg", "b.jpg"]),
            None,
        )
        photo = self._photo(2)

        units = service.expand_page_units([(1, photo, None)], None, 100)

        self.assertEqual((units[0].start, units[0].end), (1, 2))


if __name__ == "__main__":
    unittest.main()
