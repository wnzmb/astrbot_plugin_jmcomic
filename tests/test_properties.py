"""属性测试：把已修 BUG 与核心不变量写成可随机搜索反例的性质。

    python -m unittest tests.test_properties -v

依赖 hypothesis（见 requirements-dev.txt）。未安装时本组整体跳过，
不影响其余确定性测试。
"""

import asyncio
import json
import math
import re
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent))

try:
    from hypothesis import HealthCheck, given, settings as hyp_settings
    from hypothesis import strategies as st
except ImportError:  # pragma: no cover - 无 hypothesis 的环境
    HAS_HYPOTHESIS = False
else:
    HAS_HYPOTHESIS = True

if not HAS_HYPOTHESIS:  # pragma: no cover
    class _Anything:
        def __getattr__(self, name):
            return _Anything()

        def __call__(self, *args, **kwargs):
            return _Anything()

    st = _Anything()

    def given(*args, **kwargs):
        return lambda fn: fn

    def hyp_settings(*args, **kwargs):
        return lambda fn: fn

    class HealthCheck:
        too_slow = "too_slow"
        filter_too_much = "filter_too_much"


from jmcomic import JmMagicConstants  # noqa: E402

from astrbot_plugin_jmcomic.core.models import PageUnit  # noqa: E402
from astrbot_plugin_jmcomic.core.parsing import (  # noqa: E402
    extract_id,
    format_index_ranges,
    parse_positive_page,
    split_targets,
)
from astrbot_plugin_jmcomic.core.state import PluginState  # noqa: E402
from astrbot_plugin_jmcomic.services.cache import CacheService  # noqa: E402
from astrbot_plugin_jmcomic.services.catalog import CatalogService  # noqa: E402
from astrbot_plugin_jmcomic.services.checkin import CheckinService  # noqa: E402
from astrbot_plugin_jmcomic.services.download import DownloadService  # noqa: E402
from astrbot_plugin_jmcomic.services.maintenance import MaintenanceService  # noqa: E402
from astrbot_plugin_jmcomic.services.messaging import (  # noqa: E402
    IMAGE_COMMANDS,
    TEXT_PREFIXES,
    MessagingService,
)
from astrbot_plugin_jmcomic.services.pagination import PageSessionService  # noqa: E402
from astrbot_plugin_jmcomic.services.quota import FileQuotaService  # noqa: E402
from astrbot_plugin_jmcomic.services.search import SearchService  # noqa: E402
from astrbot_plugin_jmcomic.services.selection import SelectionService  # noqa: E402
from astrbot_plugin_jmcomic.services.text import TextService  # noqa: E402

NEED_HYPOTHESIS = unittest.skipUnless(HAS_HYPOTHESIS, "需要 hypothesis")

FAST = dict(max_examples=40, deadline=None)


# ===================== 公共替身 =====================
class Text:
    def safe_text(self, value, simplify=None):
        return "" if value is None else str(value)

    def mask_sensitive(self, text):
        return str(text)


class Renderer:
    def __init__(self, result=(b"PNG",)):
        self.result = result
        self.calls = []

    def render(self, text):
        self.calls.append(text)
        return list(self.result) if self.result is not None else None


class Event:
    def __init__(self, message_str=""):
        self.message_str = message_str

    def plain_result(self, text):
        return ("plain", text)

    def chain_result(self, chain):
        return ("chain", chain)


class Msg:
    def plain(self, event, text):
        return text


class Pagination:
    def __init__(self):
        self.cleared = 0
        self.remembered = []

    def clear(self, event):
        self.cleared += 1

    def remember(self, event, next_command, page, total_pages=None):
        self.remembered.append((next_command, page, total_pages))


class Page:
    def __init__(self, total, items):
        self.total = total
        self._items = list(items)

    def iter_id_title_tag(self):
        return iter(self._items)


def items_of(count):
    return [(i, f"标题{i}", ["tag"]) for i in range(1, count + 1)]


def expand_index_expr(text):
    """把 ``1-3,5`` 展开回整数集合，用于校验格式化/续传表达式。"""
    result = set()
    for part in str(text or "").split(","):
        if not part:
            continue
        if "-" in part:
            left, right = part.split("-", 1)
            result.update(range(int(left), int(right) + 1))
        else:
            result.add(int(part))
    return result


class _MemCache:
    """只实现 save_target_metadata 需要的缓存接口。"""

    def __init__(self):
        self.store = {}
        self.images = {}

    def read_metadata(self, folder):
        return dict(self.store.get(str(folder), {}))

    def write_metadata(self, folder, data):
        self.store[str(folder)] = dict(data)
        return True

    def chapter_dir(self, photo, album_dir=None):
        return f"dir/{getattr(photo, 'photo_id', '')}"

    def chapter_images(self, folder):
        return list(self.images.get(str(folder), []))

    def known_photo_position(self, photo, folder=None, album_dir=None):
        return None


# ===================== 一、解析与标识 =====================
@NEED_HYPOTHESIS
class ParsingPropertyTest(unittest.TestCase):
    @given(token=st.text(max_size=8))
    @hyp_settings(**FAST)
    def test_bug_004_page_token_only_accepts_digits(self, token):
        """BUG-004：关键词里的空格不能被误当页码；纯数字才当页码。"""
        stripped = token.strip()
        if re.fullmatch(r"\d+", stripped) and int(stripped) >= 1:
            self.assertEqual(parse_positive_page(token), int(stripped))
        else:
            with self.assertRaises(ValueError):
                parse_positive_page(token)

    @given(text=st.text(max_size=40))
    @hyp_settings(**FAST)
    def test_extract_id_returns_first_digit_run(self, text):
        found = extract_id(text)
        match = re.search(r"\d+", text)
        self.assertEqual(found, match.group() if match else None)

    @given(parts=st.lists(st.sampled_from(["1", "a2", "JM3", " 4 ", "p5", "x"]),
                          min_size=1, max_size=6))
    @hyp_settings(**FAST)
    def test_bug_029_both_commas_split_identically(self, parts):
        """BUG-029：中文全角逗号与英文逗号等价，且首尾空白被丢弃。"""
        expected = [p.strip() for p in parts if p.strip()]
        self.assertEqual(split_targets(",".join(parts)), expected)
        self.assertEqual(split_targets("，".join(parts)), expected)
        self.assertEqual(
            split_targets(",".join(split_targets(",".join(parts)))), expected
        )

    @given(values=st.lists(st.integers(1, 80), max_size=12))
    @hyp_settings(**FAST)
    def test_format_index_ranges_preserves_set(self, values):
        text = format_index_ranges(values)
        self.assertEqual(expand_index_expr(text), set(values))
        self.assertEqual(format_index_ranges(sorted(values)), text)


# ===================== 二、页段与选择 =====================
@NEED_HYPOTHESIS
class SelectionPropertyTest(unittest.TestCase):
    @given(start=st.integers(1, 60), end=st.integers(1, 60))
    @hyp_settings(**FAST)
    def test_bug_002_parse_page_range_is_ordered(self, start, end):
        """BUG-002：页段解析结果永远 start<=end 且都不小于 1。"""
        notes = []
        parsed = SelectionService.parse_page_range(f"{start}-{end}", notes)
        self.assertIsNotNone(parsed)
        self.assertLessEqual(parsed[0], parsed[1])
        self.assertGreaterEqual(parsed[0], 1)

    @given(ranges=st.lists(
        st.tuples(st.integers(1, 50), st.integers(1, 50)), max_size=8))
    @hyp_settings(**FAST)
    def test_bug_002_merge_ranges_canonical_and_union_preserving(self, ranges):
        """BUG-002：合并后有序、互不相邻/重叠，且覆盖的页集合不变。"""
        merged = SelectionService.merge_page_ranges(ranges)
        covered = set()
        for start, end in ranges:
            covered.update(range(min(start, end), max(start, end) + 1))
        actual = set()
        for start, end in merged:
            actual.update(range(start, end + 1))
        self.assertEqual(actual, covered)
        for (_a_start, a_end), (b_start, _b_end) in zip(merged, merged[1:]):
            self.assertGreater(b_start, a_end + 1)

    @given(indexes=st.lists(st.integers(1, 16), min_size=1, max_size=6))
    @hyp_settings(**FAST)
    def test_bug_019_selection_covers_exactly_requested_valid_chapters(self, indexes):
        """BUG-019：选章不重复、不缺话，非法序号单独收集。"""
        chapters = [object() for _ in range(10)]
        expr = ",".join(str(i) for i in indexes)
        selected, invalid, _notes = SelectionService.select_chapters(
            SelectionService(None, None, None), chapters, expr
        )
        chosen = [item[0] for item in selected]
        self.assertEqual(chosen, sorted(set(i for i in indexes if 1 <= i <= 10)))
        self.assertEqual(
            sorted(invalid), sorted(str(i) for i in set(indexes) if i > 10)
        )

    @given(index=st.integers(1, 10), start=st.integers(1, 40),
           end=st.integers(1, 40))
    @hyp_settings(**FAST)
    def test_bug_019_page_range_per_chapter_is_normalized(self, index, start, end):
        """BUG-019：同一话的页段被规范化到单条，且不与整话重复。"""
        chapters = [object() for _ in range(10)]
        svc = SelectionService(None, None, None)
        selected, invalid, _notes = svc.select_chapters(
            chapters, f"{index}:{start}-{end}"
        )
        self.assertEqual(invalid, [])
        self.assertEqual(len(selected), 1)
        self.assertEqual(selected[0][2], (min(start, end), max(start, end)))

        # 整话在前：随后的页段被忽略，并给出提示
        selected, _invalid, notes = svc.select_chapters(
            chapters, f"{index},{index}:{start}-{end}"
        )
        self.assertEqual(len(selected), 1)
        self.assertIsNone(selected[0][2])
        self.assertTrue(any("已选择整话" in note for note in notes))

        # 页段在前：随后的整话覆盖页段，最终仍只有一条整话
        selected, _invalid, _notes = svc.select_chapters(
            chapters, f"{index}:{start}-{end},{index}"
        )
        self.assertEqual(len(selected), 1)
        self.assertIsNone(selected[0][2])

    @given(cached=st.integers(0, 60), start=st.integers(1, 80),
           end=st.integers(1, 80), limit=st.integers(0, 25),
           declared=st.integers(0, 400))
    @hyp_settings(**FAST)
    def test_bug_030_expanded_units_cover_requested_pages(
        self, cached, start, end, limit, declared
    ):
        """BUG-030：页段下载按请求页展开，不退化，也不超出请求范围。"""
        photo = SimpleNamespace(
            photo_id="1",
            page_arr=["x"] * declared if declared else None,
            page_count=declared,
        )
        # 与真实缓存一致：图片名 00001.jpg~，数字即源页号（BUG-053）
        cache = SimpleNamespace(
            chapter_image_paths=lambda p, d=None: [
                f"{i:05}.jpg" for i in range(1, cached + 1)
            ]
        )
        svc = SelectionService(SimpleNamespace(pdf_page_limit=limit), cache, None)
        units = svc.expand_page_units([(1, photo, (start, end))], None, limit)
        covered = set()
        for unit in units:
            covered.update(range(unit.start, unit.end + 1))
            if limit > 0:
                self.assertLessEqual(unit.pages, limit)
        if cached <= 0:
            self.assertEqual(units, [PageUnit(1, photo, 1, 0, 0)])
            return
        low = max(1, min(start, cached))
        high = min(end, cached)
        if high < low:
            low, high = high, low
        self.assertEqual(covered, set(range(low, high + 1)))

    @given(start=st.integers(1, 100), end=st.integers(1, 200),
           total=st.integers(1, 300), count=st.integers(0, 120))
    @hyp_settings(**FAST)
    def test_bug_041_clamp_never_shrinks_server_total(self, start, end, total, count):
        """BUG-041 / BUG-042：按实际图片夹取页段时不得把服务端总页数改小。"""
        unit = PageUnit(1, SimpleNamespace(photo_id="1"), min(start, end),
                        max(start, end), max(total, max(start, end)))
        clamped = SelectionService.clamp_unit_to_images(unit, count)
        self.assertGreaterEqual(clamped.total, count)
        if count > 0:
            self.assertGreaterEqual(clamped.start, 1)
            self.assertLessEqual(clamped.start, clamped.end)
            self.assertLessEqual(clamped.end, count)
        whole = PageUnit(1, SimpleNamespace(photo_id="1"), 1, total, total)
        self.assertFalse(
            SelectionService.clamp_unit_to_images(whole, total).partial
        )

    @given(first=st.integers(1, 40), count=st.integers(1, 40),
           total=st.integers(1, 60), limit=st.integers(0, 25))
    @hyp_settings(**FAST)
    def test_bug_053_partial_units_use_source_page_numbers(
        self, first, count, total, limit
    ):
        """BUG-053：缺前页时页段按源页号（first..last）展开，不按现存张数。"""
        numbers = list(range(first, first + count))
        last = numbers[-1]
        cache = SimpleNamespace(
            chapter_image_paths=lambda p, d=None: [
                f"{n:05}.jpg" for n in numbers
            ]
        )
        svc = SelectionService(SimpleNamespace(pdf_page_limit=limit), cache, None)
        photo = SimpleNamespace(
            photo_id="1",
            page_arr=["x"] * max(total, last),
            page_count=max(total, last),
        )
        units = svc.expand_page_units([(1, photo, None)], None, limit)
        self.assertTrue(units)
        self.assertEqual(units[0].start, first)
        self.assertEqual(units[-1].end, last)
        for unit in units:
            self.assertGreaterEqual(unit.start, first)
            self.assertLessEqual(unit.end, last)
            if limit > 0:
                self.assertLessEqual(unit.pages, limit)
        # 再按实际图片夹一次也不得把源页段缩回 1..count
        clamped = svc.clamp_unit_to_pages(units[0], numbers)
        self.assertEqual(clamped.start, units[0].start)
        self.assertEqual(clamped.end, units[0].end)

    @given(spec=st.lists(
        st.tuples(st.integers(1, 4), st.integers(1, 40), st.integers(1, 40)),
        min_size=1, max_size=5))
    @hyp_settings(**FAST)
    def test_bug_049_resume_expr_covers_every_chapter(self, spec):
        """BUG-049：续传表达式必须覆盖每个待续章节，未下载的话不能静默消失。"""
        totals = {}
        units = []
        for index, start, end in spec:
            total = max(start, end)
            totals[index] = max(totals.get(index, 1), total)
            units.append(PageUnit(index, SimpleNamespace(photo_id=str(index)),
                                  min(start, end), max(start, end), total))
        svc = SelectionService(None, None, None)
        expr = svc.resume_expr([units])
        self.assertTrue(expr, "续传表达式不应为空")
        chapters = [object() for _ in range(max(totals))]
        selected, invalid, _notes = svc.select_chapters(chapters, expr)
        self.assertEqual(invalid, [])
        covered = set()
        for index, _photo, page_range in selected:
            total = totals[index]
            if page_range is None:
                covered.update((index, page) for page in range(1, total + 1))
            else:
                # 续传表达式允许 `3:005-`（结束页为 None，表示到本章末）
                end = total if page_range[1] is None else min(page_range[1], total)
                covered.update(
                    (index, page) for page in range(page_range[0], end + 1)
                )
        for unit in units:
            for page in range(unit.start, unit.end + 1):
                self.assertIn((unit.index, page), covered)

    @given(pages=st.lists(st.integers(1, 20), min_size=1, max_size=6),
           max_pages=st.one_of(st.none(), st.integers(1, 40)),
           max_units=st.one_of(st.none(), st.integers(1, 4)))
    @hyp_settings(**FAST)
    def test_pack_units_loses_nothing(self, pages, max_pages, max_units):
        units = [
            PageUnit(i + 1, SimpleNamespace(photo_id=str(i + 1)), 1, page, page)
            for i, page in enumerate(pages)
        ]
        groups = SelectionService.pack_units(units, max_pages, max_units)
        self.assertEqual([u for group in groups for u in group], units)
        for group in groups:
            self.assertTrue(group)
            if max_pages is not None and len(group) > 1:
                self.assertLessEqual(sum(u.pages for u in group), max_pages)
            if max_units is not None:
                self.assertLessEqual(len({u.index for u in group}), max_units)


# ===================== 三、搜索分页 =====================
@NEED_HYPOTHESIS
class SearchPropertyTest(unittest.TestCase):
    @given(tokens=st.lists(st.sampled_from(["纯爱", "巨乳", "NTR", "NTR2"]),
                           min_size=1, max_size=3),
           page=st.one_of(st.none(), st.integers(1, 99)))
    @hyp_settings(**FAST)
    def test_bug_004_multiword_keyword_is_not_split(self, tokens, page):
        """BUG-004：多词关键词整体保留，只有末尾独立数字才是页码。"""
        settings = SimpleNamespace(
            per_page=10, dual_search=False, client_type="api",
            order_map={"mv": "最新"}, convert_title=False, convert_tags=False,
        )
        svc = SearchService(settings, None, Text(), Msg(), Pagination())
        args = ["jms"] + list(tokens) + ([] if page is None else [str(page)])
        keyword, qq_page, _order_by = svc.parse_search_args(args)
        self.assertEqual(keyword, " ".join(tokens))
        self.assertEqual(qq_page, page or 1)

    def _render(self, total, count, qq_page, client_type, per_page=10):
        settings = SimpleNamespace(
            per_page=per_page, dual_search=False, client_type=client_type,
            order_map={"mv": "最新"}, convert_title=False, convert_tags=False,
        )
        svc = SearchService(settings, None, Text(), Msg(), Pagination())
        all_items = items_of(count)

        def search_method(_kw, web_page, _order_by):
            # 真实站点每网页页 80 条：必须按请求页切片，否则第 2 页会重复第 1 页
            start = (web_page - 1) * 80
            return Page(total, all_items[start:start + 80])

        async def run():
            return [
                text
                async for text in svc.render_search_page(
                    None, None, search_method,
                    "纯爱", qq_page, JmMagicConstants.ORDER_BY_LATEST,
                )
            ]

        return asyncio.run(run())

    @given(total=st.one_of(st.none(), st.integers(0, 400)),
           count=st.integers(0, 200), qq_page=st.integers(1, 12),
           client_type=st.sampled_from(["api", "html"]))
    @hyp_settings(max_examples=25, deadline=None)
    def test_bug_036_bug_048_total_semantics(self, total, count, qq_page, client_type):
        """BUG-036 / BUG-048：total<=0 视为未知；HTML 满页且 total==条目数也视为未知；
        API 的真实 total 永不丢弃。"""
        effective = total
        if effective is not None:
            if effective <= 0:
                effective = None
            elif client_type == "html" and count >= 80 and effective == count:
                effective = None

        final = self._render(total, count, qq_page, client_type)[-1]

        if effective is not None:
            max_page = math.ceil(effective / 10)
            if qq_page > max_page:
                self.assertIn(f"最多{max_page}页", final)
                self.assertNotIn("[JM", final)
                return
        else:
            self.assertNotIn("条，最多", final)

        start = (qq_page - 1) * 10
        page_items = items_of(count)[start:start + 10]
        if not page_items:
            self.assertNotIn("[JM", final)
            if effective is None and count == 0 and qq_page == 1:
                self.assertIn("没有找到", final)
            else:
                self.assertIn("没有更多结果", final)
            return

        if effective is not None:
            self.assertIn(f"共{effective}条", final)
        self.assertEqual(final.count("[JM"), len(page_items))
        self.assertIn(
            f"第{qq_page}页，第{start + 1}-{start + len(page_items)}条", final
        )

    @given(count=st.integers(1, 200), qq_page=st.integers(1, 12))
    @hyp_settings(max_examples=20, deadline=None)
    def test_bug_012_never_renders_more_than_per_page(self, count, qq_page):
        """BUG-012：每页条目数统一走 per_page，不因数据源不同而漂移。"""
        final = self._render(None, count, qq_page, "api", per_page=7)[-1]
        self.assertLessEqual(final.count("[JM"), 7)


# ===================== 四、消息与转图 =====================
@NEED_HYPOTHESIS
class MessagingPropertyTest(unittest.TestCase):
    def _service(self, enabled=True, renderer=None):
        settings = SimpleNamespace(output_image=enabled, sensitive_filter=True)
        renderer = renderer or Renderer()
        return MessagingService(settings, Text(), renderer), renderer

    @given(command=st.sampled_from(sorted(IMAGE_COMMANDS)),
           line=st.text(max_size=80).filter(lambda s: "\n" not in s))
    @hyp_settings(**FAST)
    def test_bug_043_single_line_never_renders(self, command, line):
        """BUG-043：单行状态/进度永远走文本，不因命令属于内容型就转图。"""
        service, renderer = self._service()
        result = service.plain(Event(f"/{command}"), line or "x")
        self.assertEqual(result[0], "plain")
        self.assertEqual(renderer.calls, [])

    @given(command=st.sampled_from(["jms", "jmv", "jmfav", "jmsub", "jm", "jmcheckin"]),
           prefix=st.sampled_from(TEXT_PREFIXES))
    @hyp_settings(**FAST)
    def test_bug_044_prompts_stay_text(self, command, prefix):
        """BUG-044：错误/用法/状态类提示即使多行也保持文本。"""
        service, renderer = self._service()
        body = f"{prefix} 出错了\n第二行说明\n第三行"
        result = service.plain(Event(f"/{command} add 1"), body)
        if command == "jmfav" and prefix.startswith("ℹ"):
            self.assertEqual(result[0], "chain")
            return
        self.assertEqual(result[0], "plain")
        self.assertEqual(renderer.calls, [])

    @given(sub=st.sampled_from(["mk", "new", "create", "rename", "ren",
                                "rm", "mv", "move", "export"]))
    @hyp_settings(**FAST)
    def test_bug_045_favorite_writes_stay_text_and_masked(self, sub):
        """BUG-045：收藏写操作回执不转图，且标题走敏感词替换。"""
        service, renderer = self._service()
        service.text = type("T", (Text,), {
            "mask_sensitive": lambda self, text: str(text).replace("巨乳", "juru")
        })()
        result = service.plain(Event(f"/jmfav {sub} 1 新名字"), "✅ 已修改\n第二行")
        self.assertEqual(result[0], "plain")
        self.assertEqual(renderer.calls, [])
        self.assertEqual(service.output_text(Event("/jmfav list 0"), "巨乳"), "juru")

    @given(command=st.sampled_from(["jm", "jmzip", "jmstop", "jmcheckin", "jmme"]))
    @hyp_settings(**FAST)
    def test_bug_047_non_content_commands_stay_text(self, command):
        """BUG-047：非内容型命令不参与转图判定。"""
        service, renderer = self._service()
        result = service.plain(Event(f"/{command} 1"), "第一行\n第二行\n第三行")
        self.assertEqual(result[0], "plain")
        self.assertEqual(renderer.calls, [])

    @given(sub=st.sampled_from(["123", "list", "del"]))
    @hyp_settings(**FAST)
    def test_bug_043_jmsub_entries_render(self, sub):
        """BUG-043：jmsub 的订阅回执/列表与 del 回执一致转图。"""
        service, renderer = self._service()
        result = service.plain(Event(f"/jmsub {sub}"), "✅ 已订阅\n第二行")
        self.assertEqual(result[0], "chain")
        self.assertEqual(len(renderer.calls), 1)

    @given(command=st.sampled_from(sorted(IMAGE_COMMANDS)),
           text=st.text(max_size=60))
    @hyp_settings(**FAST)
    def test_image_mode_off_always_text(self, command, text):
        service, renderer = self._service(enabled=False)
        result = service.plain(Event(f"/{command}"), text)
        self.assertEqual(result[0], "plain")
        self.assertEqual(renderer.calls, [])

    @given(sender=st.one_of(st.none(), st.text(max_size=5)))
    @hyp_settings(**FAST)
    def test_bug_013_message_budget(self, sender):
        """BUG-013：QQ 官方平台单聊 4 条、群聊 5 条，其他平台不限制。"""
        class E:
            def get_platform_name(self):
                return "qq_official"

            def get_group_id(self):
                return sender

        service, _renderer = self._service()
        self.assertEqual(service.message_budget(E()), 5 if sender else 4)

        class Other(E):
            def get_platform_name(self):
                return "telegram"

        self.assertIsNone(service.message_budget(Other()))

    @given(offset=st.integers(-10, 10))
    @hyp_settings(**FAST)
    def test_bug_013_log_offset_is_clamped(self, offset):
        """BUG-013：日志偏移越界时回退到末尾窗口，不会漏检也不会抛异常。"""
        service, _renderer = self._service()
        self.assertIn(service.log_has_violation(offset), (True, False))


# ===================== 五、文本与文件名 =====================
@NEED_HYPOTHESIS
class TextPropertyTest(unittest.TestCase):
    def _service(self, mapping):
        settings = SimpleNamespace(
            convert_enabled=False, sensitive_filter=True, convert_title=False,
            output_image=False, custom_sensitive_map=mapping,
        )
        return TextService(settings)

    @given(word=st.sampled_from(["巨乳", "純愛", "中出", "爆乳", "觸手"]))
    @hyp_settings(**FAST)
    def test_bug_021_sanitize_restore_roundtrip(self, word):
        """BUG-021：脱敏后的标签能用展示值反查回原词再搜索。"""
        service = self._service({"巨乳": "juru", "純愛": "chunai", "中出": "zhongchu"})
        masked = service.sanitize_tags([word])[0]
        self.assertEqual(service.restore_tag(masked), word)

    @given(name=st.text(max_size=120), limit=st.integers(4, 60))
    @hyp_settings(**FAST)
    def test_safe_filename_has_no_illegal_chars(self, name, limit):
        service = self._service({"巨乳": "juru"})
        result = service.safe_filename(name, max_len=limit)
        self.assertTrue(result)
        self.assertLessEqual(len(result), limit)
        for ch in '\\/:*?"<>|\n\r\t':
            self.assertNotIn(ch, result)
        self.assertFalse(
            re.search(r"(?i)\.(zip|pdf|rar|7z|jpg|jpeg|png|webp|gif|mp4|mkv|epub|txt)$",
                      result)
        )


# ===================== 六、话序号与元数据 =====================
@NEED_HYPOTHESIS
class CatalogPropertyTest(unittest.TestCase):
    def _service(self, cache):
        settings = SimpleNamespace(convert_title=False, convert_tags=False,
                                   convert_author=False)
        return CatalogService(settings, cache, Text())

    @given(pages=st.integers(0, 200),
           title=st.from_regex(r"[A-Za-z0-9]{0,6}", fullmatch=True))
    @hyp_settings(**FAST)
    def test_bug_008_bug_022_chapter_line_is_uniform(self, pages, title):
        """BUG-008/BUG-022：章节行格式统一，页数已知时必须出现「（N页）」。"""
        photo = SimpleNamespace(photo_id="123", name=title,
                                page_arr=None, page_count=pages)
        line = self._service(_MemCache()).format_chapter_line(photo, 3)
        self.assertRegex(line, r"^第\d+话 \[JM123\] ")
        # 有标题是「标题（N页）」；无标题是「（无标题，N页）」
        if pages > 0:
            self.assertIn(f"{pages}页", line)
        else:
            self.assertNotIn("页）", line)
            self.assertNotIn("有标题", line)

    @given(previous=st.integers(0, 500), images=st.integers(0, 30))
    @hyp_settings(**FAST)
    def test_bug_041_bug_046_metadata_page_count_never_shrinks(self, previous, images):
        """BUG-041 / BUG-046：拿不到可信页数时保留旧的服务端页数，不删不改小。"""
        cache = _MemCache()
        if previous > 0:
            cache.store["dir/7"] = {"page_count": previous}
        cache.images["dir/7"] = [f"{i:05d}.jpg" for i in range(1, images + 1)]
        photo = SimpleNamespace(photo_id="7", name="第1话",
                                page_arr=None, page_count=0)
        self._service(cache).save_target_metadata(
            None, "7", [photo], "album",
            selected_photos=[photo], allow_cache_pages=False,
        )
        stored = cache.store["dir/7"]
        if previous > 0:
            self.assertEqual(stored["page_count"], previous)
        else:
            self.assertNotIn("page_count", stored)

    @given(series=st.sampled_from(["0", "43164", "275013"]), flags=st.booleans())
    @hyp_settings(**FAST)
    def test_bug_001_chapter_album_detection(self, series, flags):
        """BUG-001：series_id 与 album_id 不一致即判定为章节 ID。"""
        album = SimpleNamespace(
            album_id="43164", series_id=series,
            authors=["filename"] if flags else [], tags=[],
            __iter__=lambda self: iter([]),
        )
        # series_id 命中父本 → 章节；否则退回旧特征 authors/tags == ['filename']
        expected = series not in ("0", "43164") or flags
        self.assertEqual(CatalogService.looks_like_chapter_album(album), expected)


# ===================== 七、缓存完整性 =====================
@NEED_HYPOTHESIS
class CachePropertyTest(unittest.TestCase):
    @given(images=st.integers(1, 6), declared=st.integers(0, 8),
           metadata=st.integers(0, 8), limit=st.one_of(st.none(), st.integers(0, 5)))
    @hyp_settings(max_examples=25, deadline=None)
    def test_bug_020_bug_034_completeness_rule(self, images, declared, metadata, limit):
        """BUG-020/034：完整性只按本章页数判定，且页数未知时不算残缺。"""
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for i in range(1, images + 1):
                (folder / f"{i:05d}.jpg").write_bytes(b"x")
            (folder / "metadata.json").write_text(
                json.dumps({"page_count": metadata}), encoding="utf-8"
            )
            photo = SimpleNamespace(
                photo_id="1", name="第1话",
                page_arr=["x"] * declared if declared else None,
                page_count=declared,
            )
            service = CacheService(SimpleNamespace())
            expected = declared or metadata
            if limit:
                expected = min(expected, limit)
            self.assertEqual(
                service.chapter_complete(photo, folder=folder, max_page=limit),
                expected <= 0 or images >= expected,
            )

    @given(declared=st.integers(0, 3), expected=st.integers(0, 10))
    @hyp_settings(max_examples=20, deadline=None)
    def test_bug_034_album_completeness_ignores_expected_pages(self, declared, expected):
        """BUG-034：整本完整性不看 album.page_count，传什么 expected_pages 都一样。"""
        with tempfile.TemporaryDirectory() as tmp:
            album_dir = Path(tmp) / "JM1"
            chapter = album_dir / "P1_第1话"
            chapter.mkdir(parents=True)
            for i in range(1, declared + 1):
                (chapter / f"{i:05d}.jpg").write_bytes(b"x")
            photo = SimpleNamespace(
                photo_id="1", name="第1话", save_path=str(chapter),
                page_arr=["x"] * declared if declared else None,
                page_count=declared,
            )
            service = DownloadService(
                SimpleNamespace(download_retry_times=3, download_retry_interval=0),
                None, CacheService(SimpleNamespace()), None,
            )
            # 0 张图片的章节不可能算完整；传什么 expected_pages 结果都一样
            ready = declared > 0
            self.assertEqual(
                service.album_cache_ready(album_dir, [photo], expected), ready
            )
            self.assertEqual(service.album_cache_ready(album_dir, [photo]), ready)


# ===================== 八、配额 / 分页 / 签到 / 清理 =====================
@NEED_HYPOTHESIS
class QuotaPropertyTest(unittest.TestCase):
    def _service(self, tmp, daily=0, hourly=0):
        return FileQuotaService(SimpleNamespace(
            send_state_file=Path(tmp) / "send_limits.json",
            daily_file_limit=daily, hourly_file_limit=hourly,
        ))

    @given(daily=st.integers(0, 20), hourly=st.integers(0, 20),
           used=st.integers(0, 10))
    @hyp_settings(max_examples=20, deadline=None)
    def test_quota_arithmetic_invariants(self, daily, hourly, used):
        with tempfile.TemporaryDirectory() as tmp:
            service = self._service(tmp, daily, hourly)
            service.record_file_send(used)
            service.flush()
            quota = service.file_quota()
            self.assertEqual(quota["day_count"], used)
            self.assertEqual(quota["hour_count"], used)
            for key, limit in (("day", daily), ("hour", hourly)):
                remaining = quota[f"{key}_remaining"]
                if limit <= 0:
                    self.assertIsNone(remaining)
                else:
                    self.assertEqual(remaining, max(0, limit - used))
            self.assertEqual(
                service.quota_reached(quota),
                (daily > 0 and used >= daily) or (hourly > 0 and used >= hourly),
            )

    @given(count=st.integers(1, 5))
    @hyp_settings(max_examples=15, deadline=None)
    def test_quota_roundtrip_survives_reload(self, count):
        with tempfile.TemporaryDirectory() as tmp:
            first = self._service(tmp)
            first.record_file_send(count)
            first.flush()
            second = self._service(tmp)
            self.assertEqual(second.file_quota()["day_count"], count)

    @given(minutes=st.lists(st.integers(1, 60), max_size=6))
    @hyp_settings(max_examples=15, deadline=None)
    def test_quota_prunes_older_than_24h(self, minutes):
        with tempfile.TemporaryDirectory() as tmp:
            service = self._service(tmp)
            now = datetime.now()
            fresh = [now - timedelta(minutes=m) for m in minutes]
            stale = [now - timedelta(hours=25, minutes=m) for m in minutes]
            service.save_send_times(stale + fresh)
            kept = service.load_send_times()
            self.assertEqual(len(kept), len(minutes))
            self.assertTrue(all(t >= now - timedelta(hours=24) for t in kept))


@NEED_HYPOTHESIS
class PaginationPropertyTest(unittest.TestCase):
    @given(page=st.integers(1, 20), total=st.one_of(st.none(), st.integers(1, 20)))
    @hyp_settings(**FAST)
    def test_bug_024_last_page_session_is_explicit(self, page, total):
        """BUG-024：最后一页保留会话并标记 at_last_page，便于提示「已是最后一页」。"""
        settings = SimpleNamespace(page_turn_timeout=60)
        service = PageSessionService(settings, PluginState())
        event = SimpleNamespace(unified_msg_origin="u", get_sender_id=lambda: "1")
        service.remember(event, "/jms x 2", page, total)
        session = service.get(event)
        self.assertIsNotNone(session)
        if total is not None and page >= total:
            self.assertTrue(session["at_last_page"])
            self.assertEqual(session["next_command"], "")
        else:
            self.assertNotIn("at_last_page", session)
            self.assertEqual(session["next_command"], "/jms x 2")

    @given(timeout=st.integers(-5, 0))
    @hyp_settings(**FAST)
    def test_timeout_disabled_keeps_no_session(self, timeout):
        settings = SimpleNamespace(page_turn_timeout=timeout)
        service = PageSessionService(settings, PluginState())
        event = SimpleNamespace(unified_msg_origin="u", get_sender_id=lambda: "1")
        service.remember(event, "/jms x 2", 1, 3)
        self.assertIsNone(service.get(event))

    @given(sender=st.sampled_from(["1", "2"]))
    @hyp_settings(**FAST)
    def test_sessions_are_isolated_per_sender(self, sender):
        service = PageSessionService(SimpleNamespace(page_turn_timeout=60), PluginState())
        other = "2" if sender == "1" else "1"
        service.remember(SimpleNamespace(unified_msg_origin="u",
                                         get_sender_id=lambda: sender), "/a", 1, 3)
        self.assertIsNotNone(service.get(SimpleNamespace(
            unified_msg_origin="u", get_sender_id=lambda: sender)))
        self.assertIsNone(service.get(SimpleNamespace(
            unified_msg_origin="u", get_sender_id=lambda: other)))


@NEED_HYPOTHESIS
class CheckinPropertyTest(unittest.TestCase):
    @given(data=st.recursive(
        st.none() | st.booleans() | st.integers() | st.text(max_size=20),
        lambda children: st.lists(children, max_size=3)
        | st.dictionaries(st.text(max_size=5), children, max_size=3),
        max_leaves=6))
    # 首个样例会触发 jmcomic 惰性导入，可能超过 hypothesis 默认 200ms 上限；
    # 关掉 deadline，否则会误报 FlakyFailure。
    @hyp_settings(max_examples=30, deadline=None)
    def test_bug_017_decode_never_raises(self, data):
        """BUG-017：签到 data 的结构再畸形也只能被兜底解析，不能抛给用户。"""
        result = CheckinService._decode_checkin_data(data, 1700000000)
        self.assertIsInstance(result, dict)


@NEED_HYPOTHESIS
class MaintenancePropertyTest(unittest.TestCase):
    @given(active=st.booleans())
    @hyp_settings(max_examples=10, deadline=None)
    def test_bug_031_active_album_never_cleaned(self, active):
        """BUG-031：正在下载的漫画目录不被统计进可清理范围。"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("JM1", "JM2"):
                folder = root / name / "P1_第1话"
                folder.mkdir(parents=True)
                (folder / "00001.jpg").write_bytes(b"x")
            service = MaintenanceService(SimpleNamespace(download_base_dir=root))
            report = service.scan_clean(None, {"1"} if active else set())
            if active:
                self.assertIn("JM1", report["skipped_active"])
                self.assertEqual(report["files"], 1)
            else:
                self.assertEqual(report["skipped_active"], [])
                self.assertEqual(report["files"], 2)


# ===================== 九、BUG 覆盖矩阵 =====================
# 已修 BUG → 覆盖方式。property 表示本文件有 hypothesis 属性测试；
# deterministic 表示依赖网络/平台/文件系统副作用，由既有确定性回归测试固定。
BUG_MATRIX = {
    1: "property", 2: "property", 3: "deterministic", 4: "property",
    6: "deterministic", 7: "deterministic", 8: "property", 9: "deterministic",
    10: "deterministic", 11: "deterministic", 12: "property", 13: "property",
    14: "deterministic", 17: "property", 18: "deterministic", 19: "property",
    20: "property", 21: "property", 22: "property", 23: "deterministic",
    24: "property", 25: "deterministic", 27: "deterministic", 29: "property",
    30: "property", 31: "property", 33: "deterministic", 34: "property",
    35: "deterministic", 36: "property", 37: "deterministic", 39: "deterministic",
    40: "deterministic", 41: "property", 42: "property", 43: "property",
    44: "property", 45: "property", 46: "property", 47: "property",
    48: "property", 49: "property", 50: "deterministic", 51: "deterministic",
    52: "deterministic", 53: "property",
}

EXCLUDED = {5, 15, 16, 26, 28, 32, 38}


class BugMatrixTest(unittest.TestCase):
    def test_matrix_covers_every_fixed_bug(self):
        """矩阵必须覆盖 BUG 索引里全部已修条目，且只排除误报/未修条目。"""
        self.assertEqual(set(BUG_MATRIX), set(range(1, 54)) - EXCLUDED)
        self.assertTrue(set(BUG_MATRIX.values()) <= {"property", "deterministic"})

    def test_property_entries_really_exist_in_this_module(self):
        """标为 property 的 BUG，本文件里必须有带该编号的属性测试。"""
        source = Path(__file__).read_text(encoding="utf-8")
        for bug, kind in BUG_MATRIX.items():
            if kind == "property":
                self.assertIn(f"BUG-{bug:03d}", source, f"缺少 BUG-{bug:03d} 属性测试")


if __name__ == "__main__":
    unittest.main()
