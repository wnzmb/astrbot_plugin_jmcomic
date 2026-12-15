import asyncio
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent))

from jmcomic import JmMagicConstants  # noqa: E402

from astrbot_plugin_jmcomic.services.search import SearchService  # noqa: E402


class FakeSettings:
    def __init__(self, per_page=10, dual_search=False, client_type="api"):
        self.per_page = per_page
        self.dual_search = dual_search
        self.client_type = client_type
        self.order_map = {"mv": "最新"}
        self.convert_title = False
        self.convert_tags = False


class FakeText:
    def safe_text(self, value, _convert=False):
        return value


class FakeMessaging:
    def plain(self, event, text):
        return text


class FakePagination:
    def __init__(self):
        self.cleared = 0
        self.remembered = []

    def clear(self, event):
        self.cleared += 1

    def remember(self, event, next_command, page, total_pages=None):
        self.remembered.append((next_command, page, total_pages))


class FakePage:
    def __init__(self, total, items):
        self.total = total
        self._items = list(items)

    def iter_id_title_tag(self):
        return iter(self._items)


def make_items(count, start=1):
    return [(i, f"标题{i}", ["tag"]) for i in range(start, start + count)]


class SearchRenderTest(unittest.TestCase):
    def setUp(self):
        self.pagination = FakePagination()
        self.service = SearchService(
            FakeSettings(), None, FakeText(), FakeMessaging(), self.pagination
        )

    def render(self, page, qq_page=1, keyword="纯爱"):
        calls = []

        def search_method(kw, web_page, order_by):
            calls.append((kw, web_page, order_by))
            return page

        async def run():
            return [
                text
                async for text in self.service.render_search_page(
                    None,
                    None,
                    search_method,
                    keyword,
                    qq_page,
                    JmMagicConstants.ORDER_BY_LATEST,
                )
            ]

        return asyncio.run(run()), calls

    def test_bug_036_html_total_zero_with_items_still_renders(self):
        """BUG-036：镜像页 total=0 但有 80 条，不能判成「没有找到」。"""
        messages, _ = self.render(FakePage(0, make_items(80)))

        reply = messages[-1]
        self.assertIn("[JM1]", reply)
        self.assertIn("第1页，第1-10条", reply)
        self.assertNotIn("没有找到", reply)
        self.assertNotIn("共0条", reply)
        self.assertIn("下一页：/jms 纯爱 2", reply)

    def test_bug_036_html_total_zero_and_empty_items_is_no_result(self):
        messages, _ = self.render(FakePage(0, []))

        self.assertIn("没有找到", messages[-1])

    def test_unknown_total_small_page_has_no_next_hint(self):
        messages, _ = self.render(FakePage(0, make_items(3)))

        reply = messages[-1]
        self.assertIn("[JM3]", reply)
        self.assertNotIn("下一页", reply)
        self.assertEqual(self.pagination.remembered[-1][2], 1)

    def test_unknown_total_beyond_items_reports_no_more(self):
        messages, calls = self.render(FakePage(0, []), qq_page=9)

        self.assertIn("第9页没有更多结果了", messages[-1])
        self.assertEqual(calls[0][1], 2)  # 第 2 个网页页
        self.assertEqual(self.pagination.cleared, 2)  # 进入时 + 无结果时各一次

    def test_known_total_page_out_of_range(self):
        messages, _ = self.render(FakePage(5, make_items(10)), qq_page=2)

        self.assertIn("共5条，最多1页", messages[-1])

    def test_known_total_still_shows_total(self):
        messages, _ = self.render(FakePage(5, make_items(5)))

        reply = messages[-1]
        self.assertIn("共5条", reply)
        self.assertNotIn("下一页", reply)

    def test_bug_048_html_fallback_total_does_not_cap_pages(self):
        """BUG-048：2.7.16 把 total 兜底成本页条目数，不能当真实总数。

        HTML 下 80 条满页 + total=80 时，真实结果可能远多于 80；
        若当真实值用，第 9 页会被误判越界。
        """
        self.service.settings.client_type = "html"
        messages, _ = self.render(FakePage(80, make_items(80)), qq_page=9)

        reply = messages[-1]
        self.assertNotIn("最多8页", reply)
        self.assertIn("[JM", reply)

    def test_bug_048_api_real_total_equal_to_page_size_is_kept(self):
        """API 模式下 total 就是真实总数，即使恰好等于 80 也不能当未知。"""
        self.service.settings.client_type = "api"
        messages, _ = self.render(FakePage(80, make_items(80)), qq_page=9)

        self.assertIn("共80条，最多8页", messages[-1])

    def test_bug_048_html_real_total_is_kept(self):
        """HTML 下能解析到真实总数时（不等于本页条目数）照常生效。"""
        self.service.settings.client_type = "html"
        messages, _ = self.render(FakePage(12345, make_items(80)), qq_page=9)

        self.assertIn("共12345条", messages[-1])

    def test_bug_048_html_short_page_keeps_fallback_total(self):
        """本页不满 80 条时，total=本页条目数就是真实值，不能丢。"""
        self.service.settings.client_type = "html"
        messages, _ = self.render(FakePage(5, make_items(5)), qq_page=1)

        reply = messages[-1]
        self.assertIn("共5条", reply)
        self.assertNotIn("下一页", reply)


if __name__ == "__main__":
    unittest.main()
