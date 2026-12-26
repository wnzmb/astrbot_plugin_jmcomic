"""下载选择：参数解析、ID 识别、-c 话/页段解析、页段展开与分册规划。"""

import asyncio
import re

from ..core import jmcompat
from ..core.models import PageUnit
from ..core.parsing import extract_id, format_index_ranges, split_targets
from .catalog import get_album_detail_compat


class SelectionService:
    def __init__(self, settings, cache, state):
        self.settings = settings
        self.cache = cache
        self.state = state

    # ========== 参数 / ID ==========
    @staticmethod
    def parse_download_items(args):
        """解析 /jm 的目标组与各自选项，返回 ``[(target_str, chapter_expr)]``。

        语法：``-c`` / ``-latest`` 绑定到它前面尚未绑定选项的目标组；
        逗号分隔的同一组共享一个选项。
          /jm 111,222 -c 1-2      → [("111,222", "1-2")]
          /jm 111 -c 1 222 -c 2   → [("111", "1"), ("222", "2")]
          /jm 111 -c 1 222        → [("111", "1"), ("222", None)]
        """
        items = []
        pending = []
        index = 1
        while index < len(args):
            token = args[index]
            if token in ("-c", "--chapters"):
                if not pending:
                    raise ValueError("-c 前面需要先写漫画/章节ID")
                if index + 1 >= len(args):
                    raise ValueError(
                        "-c 后面需要填写话或页段，例如 -c 31-40 或 -c 5:201-400"
                    )
                items.append((",".join(pending), args[index + 1]))
                pending = []
                index += 2
            elif token in ("-latest", "--latest"):
                if not pending:
                    raise ValueError("-latest 前面需要先写漫画ID")
                if index + 1 >= len(args):
                    raise ValueError("-latest 后面需要填写话数，例如 -latest 5")
                raw = str(args[index + 1]).strip()
                if not raw.isdigit() or int(raw) <= 0:
                    raise ValueError("-latest 需要大于 0 的整数，例如 -latest 5")
                items.append((",".join(pending), f"latest:{int(raw)}"))
                pending = []
                index += 2
            elif token.startswith("-"):
                raise ValueError(f"无法识别的选项：{token}")
            else:
                pending.append(token)
                index += 1
        if pending:
            items.append((",".join(pending), None))
        return items

    @classmethod
    def parse_download_args(cls, args):
        """兼容单组参数的旧接口：返回 ``(target, chapter_expr)``。

        多个目标使用不同 ``-c`` / ``-latest`` 时无法压成一个表达式，
        调用方应改用 ``parse_download_items()``。
        """
        items = cls.parse_download_items(args)
        if not items:
            return "", None
        if len(items) == 1:
            return items[0]
        exprs = {expr for _target, expr in items}
        if len(exprs) == 1:
            return ",".join(target for target, _expr in items), items[0][1]
        raise ValueError(
            "多个目标使用了不同的 -c/-latest，请按目标分别书写，"
            "例如：/jm 111 -c 1 222 -c 2"
        )

    @staticmethod
    def split_targets(target_str):
        """按英文/中文逗号拆分多目标（实现见 `core.parsing.split_targets`）。"""
        return split_targets(target_str)

    @staticmethod
    def normalize_target(token):
        """支持 123 / JM123 / a123(漫画) / p123(章节)"""
        token = str(token).strip()
        prefix = ""
        # 负数/正号不是合法ID，不能从 "-1" 里提取出 "1"
        if token.startswith(("-", "+")):
            return prefix, token
        if len(token) > 1 and token[0].lower() in ("a", "p") and token[1:].isdigit():
            prefix = token[0].lower()
            token = token[1:]
        target_id = extract_id(token) or token
        return prefix, str(target_id)

    async def resolve_target(self, client, token):
        """识别输入是漫画ID还是章节ID，并返回章节列表。"""
        prefix, target_id = self.normalize_target(token)
        if not target_id.isdigit():
            raise ValueError(f"无效ID：{token}")

        cache_key = f"{prefix}:{target_id}" if prefix else target_id
        kind = self.state.id_type_cache.get(cache_key)
        album_probe = None
        photo_probe = None

        if kind is None:
            if prefix == "a":
                kind = "album"
            elif prefix == "p":
                kind = "photo"
            else:
                # 先按章节探测：章节所属漫画ID与输入不同，说明输入是章节。
                # 首章ID可能与漫画ID相同，这种情况仍按漫画处理。
                missing_exc = jmcompat.exceptions("MissingAlbumPhotoException")
                try:
                    photo_probe = await asyncio.to_thread(client.get_photo_detail, target_id)
                    parent_id = str(getattr(photo_probe, "album_id", ""))
                    if parent_id and parent_id != target_id:
                        kind = "photo"
                    else:
                        album_probe = await asyncio.to_thread(get_album_detail_compat, client, target_id)
                        kind = "album"
                except missing_exc:
                    album_probe = await asyncio.to_thread(get_album_detail_compat, client, target_id)
                    kind = "album"
            self.state.id_type_cache[cache_key] = kind

        if kind == "album":
            album = album_probe or await asyncio.to_thread(get_album_detail_compat, client, target_id)
            chapters = list(album) if hasattr(album, "__iter__") else []
            return {
                "kind": "album",
                "id": str(target_id),
                "album": album,
                "photo": None,
                "chapters": chapters,
            }

        photo = photo_probe or await asyncio.to_thread(client.get_photo_detail, target_id)
        album = getattr(photo, "from_album", None)
        if album is None:
            parent_id = str(getattr(photo, "album_id", "") or "")
            if parent_id and parent_id != target_id:
                try:
                    album = await asyncio.to_thread(get_album_detail_compat, client, parent_id)
                except Exception:
                    album = None
        return {
            "kind": "photo",
            "id": str(target_id),
            "album": album,
            "photo": photo,
            "chapters": [photo],
        }

    # ========== 页段 ==========
    @staticmethod
    def parse_page_range(part, notes):
        """解析页段：201-400 / 201- / 201，返回 (start, end|None)"""
        raw = str(part).strip()
        if not raw:
            notes.append("页码范围为空，已忽略")
            return None
        if "-" in raw:
            left, right = raw.split("-", 1)
            left, right = left.strip(), right.strip()
            if not left.isdigit() or (right and not right.isdigit()):
                notes.append(f"页码 {part} 格式不正确，已忽略")
                return None
            start = int(left)
            end = int(right) if right else None
            if start <= 0 or (end is not None and end <= 0):
                notes.append(f"页码 {part} 必须大于 0，已忽略")
                return None
            if end is not None and start > end:
                notes.append(f"页码 {part} 范围倒置，已按 {end}-{start} 处理")
                start, end = end, start
            return start, end
        if raw.isdigit():
            value = int(raw)
            if value <= 0:
                notes.append(f"页码 {part} 必须大于 0，已忽略")
                return None
            return value, value
        notes.append(f"页码 {part} 格式不正确，已忽略")
        return None

    @staticmethod
    def merge_page_ranges(ranges):
        """只合并重叠或相邻的页段，保留不连续区间。

        入参/返回值为 [(起始页, 结束页或None)]；结束页为 None 表示到本章末。
        """
        values = []
        for item in ranges or []:
            try:
                start = int(item[0])
                end = None if item[1] is None else int(item[1])
            except (TypeError, ValueError, IndexError):
                continue
            if start <= 0:
                continue
            if end is not None and end < start:
                start, end = end, start
            if start <= 0:
                continue
            values.append((start, end))
        values.sort(key=lambda item: (item[0], item[1] is None))

        merged = []
        for start, end in values:
            if not merged:
                merged.append((start, end))
                continue
            last_start, last_end = merged[-1]
            if last_end is None:
                # 上一段已经覆盖到本章末，后续页段都被包含
                continue
            if start <= last_end + 1:
                if end is None or end > last_end:
                    merged[-1] = (last_start, end)
            else:
                merged.append((start, end))
        return merged

    # ========== 话选择 ==========
    def select_chapters(self, chapters, expr):
        """解析 -c：2 / 2-4 / 2,5,7 / 5:201-400 / 5:1-5,5:10-15

        返回 ([(原序号, photo, 页段或None)], 无效项, 提示)
        页段为 (起始页, 结束页或None)，页码从 1 开始；同一章节的
        不连续页段会保留为多条记录，便于分别打包。
        """
        expr = str(expr) if expr is not None else ""
        if expr.lower().startswith("latest:"):
            raw = expr.split(":", 1)[1].strip()
            if not raw.isdigit() or int(raw) <= 0:
                return [], [expr], ["-latest 需要大于 0 的整数"]
            count = min(int(raw), len(chapters))
            if count <= 0:
                return [], [expr], ["漫画没有可用话"]
            expr = f"{len(chapters) - count + 1}-{len(chapters)}"
        all_items = [(i + 1, ch, None) for i, ch in enumerate(chapters)]
        if not expr:
            return all_items, [], []

        indexes = set()
        whole_indexes = set()
        page_ranges = {}
        invalid = []
        notes = []
        for part in re.split(r"[,，]", str(expr)):
            part = part.strip()
            if not part:
                continue
            if ":" in part or "：" in part:
                chapter_part, page_part = re.split(r"[:：]", part, maxsplit=1)
                chapter_part = chapter_part.strip()
                if not chapter_part.isdigit():
                    invalid.append(part)
                    notes.append(f"{part} 页码范围只能用于单个话，例如 5:201-400")
                    continue
                value = int(chapter_part)
                if value <= 0:
                    invalid.append(part)
                    continue
                page_range = self.parse_page_range(page_part, notes)
                if page_range is None:
                    invalid.append(part)
                    continue
                if value in whole_indexes:
                    notes.append(f"第{value}话已选择整话，忽略其页段 {part}")
                    continue
                page_ranges.setdefault(value, []).append(page_range)
                indexes.add(value)
            elif "-" in part:
                left, right = part.split("-", 1)
                if left.strip().isdigit() and right.strip().isdigit():
                    start, end = int(left), int(right)
                    if start <= 0 or end <= 0:
                        invalid.append(part)
                        continue
                    if start > end:
                        notes.append(f"{part} 范围倒置，已按 {end}-{start} 处理")
                        start, end = end, start
                    # 防止恶意超长范围占用内存；正常漫画章节数远小于此值
                    if end - start > 10000:
                        invalid.append(part)
                        notes.append(f"{part} 范围过大，已忽略")
                        continue
                    indexes.update(range(start, end + 1))
                    for value in range(start, end + 1):
                        whole_indexes.add(value)
                        page_ranges.pop(value, None)
                else:
                    invalid.append(part)
                    notes.append(f"{part} 不是有效话格式，已忽略")
            elif part.isdigit():
                value = int(part)
                if value <= 0:
                    invalid.append(part)
                else:
                    indexes.add(value)
                    whole_indexes.add(value)
                    page_ranges.pop(value, None)
            else:
                invalid.append(part)
                notes.append(f"{part} 不是有效章节格式，已忽略")

        selected = []
        for index in sorted(indexes):
            if not 1 <= index <= len(chapters):
                invalid.append(str(index))
                continue
            if index in whole_indexes:
                selected.append((index, chapters[index - 1], None))
                continue
            for page_range in self.merge_page_ranges(page_ranges.get(index, [])):
                selected.append((index, chapters[index - 1], page_range))
        return selected, invalid, notes

    # ========== 页段展开 / 分册 ==========
    @staticmethod
    def photo_page_total(photo, cached_total):
        """章节真实总页数：优先服务端 page_arr / page_count，未知时用缓存页数。

        页段下载只缓存 1..N 的前缀，若用缓存页数当 total，`end < total` 永远
        不成立，文件名就不会带 `_p001-010` 后缀（BUG-030 遗留）。
        """
        page_arr = getattr(photo, "page_arr", None)
        try:
            if page_arr:
                return len(page_arr)
        except TypeError:
            pass
        try:
            count = int(getattr(photo, "page_count", 0) or 0)
        except (TypeError, ValueError):
            count = 0
        return count if count > 0 else cached_total

    @staticmethod
    def clamp_unit_to_images(unit, image_count):
        """按实际图片数夹取页段，但保留服务端总页数用于页段命名。

        前缀下载后实际图片可能只有 1..N 张，如果把 total 改成 N，
        `partial = end < total` 就不成立，文件名会丢掉 `_p001-010` 后缀。
        """
        count = max(0, int(image_count))
        start = max(1, min(unit.start, count)) if count else unit.start
        end = min(unit.end, count) if count else unit.end
        return unit._replace(start=start, end=end, total=max(unit.total, count))

    @staticmethod
    def clamp_unit_to_pages(unit, pages):
        """按现存图片的源页号夹取页段（BUG-053）。

        缺前页时现存图片是 00006~00019，页段应保持 6~19，而不是 1~14；
        `pages` 为升序源页号列表，空列表时保持原样（调用方会跳过该段）。
        """
        if not pages:
            return unit
        lo = max(1, min(unit.start, pages[-1]))
        hi = min(unit.end, pages[-1])
        if hi < lo:
            lo, hi = hi, lo
        covered = [page for page in pages if lo <= page <= hi]
        if covered:
            lo, hi = covered[0], covered[-1]
        return unit._replace(start=lo, end=hi, total=max(unit.total, pages[-1]))

    def _cached_page_numbers(self, photo, album_dir):
        """章节现存图片的源页号；缓存实现不支持或文件名非数字序号时返回 None。"""
        getter = getattr(self.cache, "chapter_image_numbers", None)
        if getter is not None:
            try:
                numbers = getter(photo, album_dir)
            except Exception:
                numbers = None
            if numbers:
                return list(numbers)
        return self.image_numbers(self.cache.chapter_image_paths(photo, album_dir))

    def expand_page_units(self, selected, album_dir, page_limit):
        """把选中章节展开成页段。

        完整章节是一个页段；只有单章超过 page_limit 时才切成多个页段。
        页段按「源页号」表达：部分下载缺前页时，现存 00006~00019 展开为
        6~19，而不是 1~14（BUG-053）。
        """
        units = []
        for index, photo, page_range in selected:
            numbers = self._cached_page_numbers(photo, album_dir)
            cached_total = len(numbers) if numbers else len(
                self.cache.chapter_image_paths(photo, album_dir)
            )
            if cached_total <= 0:
                units.append(PageUnit(index, photo, 1, 0, 0))
                continue
            total = self.photo_page_total(photo, cached_total)
            if numbers:
                page_start, page_end = numbers[0], numbers[-1]
            else:
                page_start, page_end = 1, cached_total
            start, end = page_start, page_end
            if page_range:
                start = max(page_start, min(int(page_range[0]), page_end))
                end = (
                    page_end
                    if page_range[1] is None
                    else min(int(page_range[1]), page_end)
                )
                if end < start:
                    start, end = end, start
            if page_limit and page_limit > 0:
                cursor = start
                while cursor <= end:
                    chunk_end = min(end, cursor + page_limit - 1)
                    units.append(PageUnit(index, photo, cursor, chunk_end, total))
                    cursor = chunk_end + 1
            else:
                units.append(PageUnit(index, photo, start, end, total))
        return units

    @staticmethod
    def image_numbers(images):
        """每张图片的源页号（00006.jpg → 6）；任一文件名不是数字序号时返回 None。"""
        numbers = []
        for image in images or []:
            stem = getattr(image, "stem", None)
            if stem is None:
                stem = str(image).rsplit(".", 1)[0].rsplit("/", 1)[-1]
            if not str(stem).isdigit():
                return None
            numbers.append(int(stem))
        return numbers or None

    def slice_images_for_unit(self, unit, images, numbers=None):
        """按页段取图片：有源页号时按源页号取，文件名非数字序号时按位置取。"""
        if numbers is None:
            numbers = self.image_numbers(images)
        if numbers is not None and len(numbers) == len(images):
            return [
                image for image, page in zip(images, numbers)
                if unit.start <= page <= unit.end
            ]
        start = max(1, min(unit.start, len(images)))
        end = min(unit.end, len(images))
        if end < start:
            return []
        return images[start - 1:end]

    @staticmethod
    def pack_units(units, max_pages=None, max_units=None):
        """按页段贪心装册：页数或份数先到上限就换下一个"""
        groups = []
        current = []
        current_pages = 0
        for unit in units:
            if current:
                over_pages = max_pages is not None and current_pages + unit.pages > max_pages
                over_units = (
                    max_units is not None
                    and len({item.index for item in current}) >= max_units
                )
                if over_pages or over_units:
                    groups.append(current)
                    current = []
                    current_pages = 0
            current.append(unit)
            current_pages += unit.pages
        if current:
            groups.append(current)
        return groups

    def normalize_selected_ranges(self, selected, album_dir):
        """下载完成后按现存图片的源页号夹取页码，返回 (新选择, 提示)

        缺前页时现存图片是 00006~00019：可用范围是 6~19，提示里的
        「只有 N 页」仍指现存张数 N=14，两者含义不同（BUG-053）。
        """
        result = []
        notes = []
        for index, photo, page_range in selected:
            if not page_range:
                result.append((index, photo, None))
                continue
            numbers = self._cached_page_numbers(photo, album_dir)
            count = len(numbers) if numbers else len(
                self.cache.chapter_image_paths(photo, album_dir)
            )
            start, end = page_range
            if count <= 0:
                result.append((index, photo, page_range))
                continue
            page_start = numbers[0] if numbers else 1
            page_end = numbers[-1] if numbers else count
            if start > page_end:
                notes.append(
                    f"第{index}话当前缓存只有{count}页（可能下载失败），"
                    f"页码 {start} 超出范围，已忽略该话"
                )
                continue
            if start < page_start:
                notes.append(
                    f"第{index}话当前缓存只有{count}页（可能下载失败），"
                    f"起始页已调整为{page_start}"
                )
                start = page_start
            if end is not None and end > page_end:
                notes.append(
                    f"第{index}话当前缓存只有{count}页（可能下载失败），"
                    f"结束页已调整为{page_end}"
                )
                end = page_end
            if end is not None and end < start:
                start, end = end, start
            result.append((index, photo, (start, end)))
        return result, notes

    def plan_pdf_groups(self, selected, album_dir=None):
        """规划 PDF：整章优先，仅单章超过页数上限时按页切分"""
        units = self.expand_page_units(selected, album_dir, self.settings.pdf_page_limit)
        return self.pack_units(units, max_pages=self.settings.pdf_page_limit)

    def plan_zip_groups(self, selected, album_dir=None):
        """规划 ZIP：最多 zip_group_size 章，且不超过 zip_page_limit 页"""
        units = self.expand_page_units(selected, album_dir, self.settings.zip_page_limit)
        return self.pack_units(
            units,
            max_pages=self.settings.zip_page_limit or None,
            max_units=self.settings.zip_group_size,
        )

    def resume_expr(self, groups):
        """把剩余分组压缩成 -c 表达式，页段从哪页开始就写哪页

        同一章节的多个不连续页段必须分别输出，不能把中间未下载的页
        合并进来。只有重叠或相邻的页段才会合并。
        """
        info = {}
        order = []
        for group in groups:
            for unit in group:
                if unit.index not in info:
                    info[unit.index] = {"ranges": [], "total": unit.total}
                    order.append(unit.index)
                info[unit.index]["ranges"].append((unit.start, unit.end))

        parts = []
        whole = []

        def flush_whole():
            if whole:
                parts.append(format_index_ranges(whole))
                whole.clear()

        for index in order:
            total = info[index]["total"]
            ranges = self.merge_page_ranges(info[index]["ranges"])
            # 本章没有任何可表达的页段（典型是整章一张图都没下到，页段为 1..0）：
            # 必须按「整章重下」输出，否则该章会从续传表达式里悄悄消失，
            # 用户照提示重跑也补不回来（BUG-049）。
            if not ranges or any(
                start <= 1 and end is not None and end >= total
                for start, end in ranges
            ):
                whole.append(index)
                continue
            flush_whole()
            for start, end in ranges:
                end_text = "" if end is None or end >= total else f"{end:03d}"
                parts.append(f"{index}:{start:03d}-{end_text}")
        flush_whole()
        return ",".join(part for part in parts if part)
