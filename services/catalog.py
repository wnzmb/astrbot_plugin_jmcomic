"""漫画/章节元信息：标题、话序号、页数、信息页文案、畸形章节 album 检测。"""

import asyncio
from datetime import datetime

from astrbot.api import logger

from ..core.parsing import format_index_token


def get_album_detail_compat(client, album_id):
    """获取漫画详情，并关闭 jmcomic 2.7.10+ 的章节 ID 自动重定向。

    2.7.10 起 API 客户端的 ``get_album_detail`` 默认 ``allow_redirect=True``，
    传入多章本子的子章节 ID 时会静默返回父本子，导致 ``/jmv``、``/jmlist``、
    ``/jmc``、``/jmsub`` 的「章节 ID → 提示父本」路径失效（用户以为查的是章节，
    实际看到的是整本）。这里显式传 ``allow_redirect=False``，保留畸形 album
    识别；旧版库和 HTML 客户端没有该参数，回退到原调用。
    """
    try:
        return client.get_album_detail(album_id, allow_redirect=False)
    except TypeError:
        return client.get_album_detail(album_id)


class CatalogService:
    def __init__(self, settings, cache, text):
        self.settings = settings
        self.cache = cache
        self.text = text
        # 后台预取：每个 album 只保留一个任务；同一话共用 inflight，避免重复请求
        self._prefetch_tasks = {}
        self._inflight = {}
        self._prefetch_semaphore = None

    @staticmethod
    def text_list(value):
        if value is None:
            return []
        if isinstance(value, str):
            value = [value]
        return [str(item) for item in value if str(item).strip()]

    # ========== 标题 ==========
    def album_display_title(self, album, album_dir=None):
        name = getattr(album, "name", "") if album is not None else ""
        if name:
            return self.text.safe_text(str(name), self.settings.convert_title)
        metadata = self.cache.read_metadata(album_dir)
        return metadata.get("title_display") or metadata.get("title") or ""

    def chapter_display_title(self, photo, index=1, folder=None, album_dir=None):
        name = getattr(photo, "name", "") if photo is not None else ""
        if name:
            return self.text.safe_text(str(name), self.settings.convert_title)

        metadata = self.cache.read_metadata(folder)
        if metadata.get("title_display") or metadata.get("title"):
            return metadata.get("title_display") or metadata.get("title")

        photo_id = str(getattr(photo, "photo_id", "") or "")
        album_metadata = self.cache.read_metadata(album_dir)
        for item in album_metadata.get("chapters", []) or []:
            if photo_id and str(item.get("photo_id", "")) == photo_id:
                return item.get("title_display") or item.get("title") or f"第{index}话"
        return f"第{index}话"

    # ========== 页数 ==========
    @staticmethod
    def photo_page_count(photo):
        """读取章节页数；API 通常提供 page_arr，缺失时回退 page_count/total。"""
        try:
            page_arr = getattr(photo, "page_arr", None)
            if page_arr is not None:
                count = len(page_arr)
                if count > 0:
                    return count
        except Exception:
            pass
        for attr in ("page_count", "total"):
            try:
                value = int(getattr(photo, attr, 0) or 0)
                if value > 0:
                    return value
            except (TypeError, ValueError):
                continue
        return 0

    def photo_range_pages(self, photo, page_range=None):
        total = self.photo_page_count(photo)
        if total <= 0:
            return 0
        if not page_range:
            return total
        start, end = int(page_range[0]), page_range[1]
        start = max(1, min(start, total))
        end = total if end is None else min(int(end), total)
        if end < start:
            start, end = end, start
        return max(0, end - start + 1)

    async def _fetch_page_count_detail(self, client, photo, position):
        """抓单话详情里的 page_arr，返回 (photo_id, count, position)。"""
        photo_id = str(getattr(photo, "photo_id", "") or "")
        if not photo_id:
            return None
        try:
            detail = await asyncio.to_thread(
                client.get_photo_detail,
                photo_id,
                fetch_album=False,
                fetch_scramble_id=False,
            )
        except Exception as e:
            logger.warning(f"获取第{position}话页数失败: {e}")
            return None
        page_arr = getattr(detail, "page_arr", None)
        count = len(page_arr or []) if page_arr is not None else 0
        if count <= 0:
            try:
                count = int(getattr(detail, "page_count", 0) or 0)
            except (TypeError, ValueError):
                count = 0
        if count <= 0:
            return None
        if not getattr(photo, "name", "") and getattr(detail, "name", ""):
            photo.name = detail.name
        photo.page_count = count
        photo._page_count_from_cache = False
        return photo_id, count, position

    async def _fetch_page_count(self, client, photo, position):
        """前台和后台共用的单话页数任务；同一 photo_id 不重复请求。"""
        photo_id = str(getattr(photo, "photo_id", "") or "")
        if not photo_id:
            return None
        existing = self._inflight.get(photo_id)
        if existing is not None:
            try:
                return await existing
            except Exception:
                return None
        task = asyncio.create_task(
            self._fetch_page_count_detail(client, photo, position)
        )
        self._inflight[photo_id] = task
        try:
            return await task
        finally:
            self._inflight.pop(photo_id, None)

    async def enrich_chapter_pages(self, client, album_id, photos, start_index=1):
        """为当前可见的话补齐页数，并把结果写回 album metadata。

        `/album` 的 series 只有 id/name/sort，没有 page_arr；这里只对调用方
        传入的可见话（jmv 前 10 话、jmlist 当前页 10 话）请求 `/chapter`，
        每个漫画第一次查看会多最多 10 个请求，之后直接读 metadata 缓存。
        """
        visible = list(photos or [])
        if not visible or client is None:
            return {}

        cached = self.cache.read_album_page_counts(album_id)
        counts = {}
        indexes = {}
        missing = []
        for offset, photo in enumerate(visible):
            photo_id = str(getattr(photo, "photo_id", "") or "")
            if not photo_id:
                continue
            position = self.photo_position(photo, start_index + offset)
            indexes[photo_id] = position
            count = self.photo_page_count(photo)
            if count <= 0:
                count = cached.get(photo_id, 0)
                if count > 0:
                    # 只用于展示，不伪造 page_arr，避免影响整本总页数累加
                    photo.page_count = count
                    photo._page_count_from_cache = True
            if count > 0:
                counts[photo_id] = count
            else:
                missing.append((photo_id, photo, position))

        if not missing:
            return counts

        by_id = {photo_id: photo for photo_id, photo, _position in missing}
        results = await asyncio.gather(
            *(
                self._fetch_page_count(client, photo, position)
                for _photo_id, photo, position in missing
            )
        )
        fetched = {}
        for result in results:
            if result:
                photo_id, count, _position = result
                fetched[photo_id] = count
                photo = by_id.get(photo_id)
                if photo is not None:
                    photo.page_count = count
        if fetched:
            counts.update(fetched)
            self.cache.update_album_page_counts(album_id, fetched, indexes)
        return counts

    def schedule_page_prefetch(self, client, album_id, chapters, start_index, page_size):
        """当前页之后预取 N 页话页数；同一 album 只跑一个后台任务。

        start_index 是下一话在 chapters 里的 0-based 下标。任务只做 best-effort，
        用户跳到更后面的页时前台仍会立即补齐当前页。
        """
        pages = int(getattr(self.settings, "page_prefetch_pages", 0) or 0)
        if pages <= 0 or client is None:
            return
        album_key = str(album_id)
        task = self._prefetch_tasks.get(album_key)
        if task is not None and not task.done():
            return
        chapters = list(chapters or [])
        page_size = max(1, int(page_size or 1))
        start = max(0, int(start_index or 0))
        end = min(len(chapters), start + pages * page_size)
        targets = [(index + 1, chapters[index]) for index in range(start, end)]
        if not targets:
            return
        try:
            task = asyncio.create_task(
                self._prefetch_pages(client, album_key, targets)
            )
        except RuntimeError:
            return
        self._prefetch_tasks[album_key] = task

        def cleanup(done):
            if self._prefetch_tasks.get(album_key) is done:
                self._prefetch_tasks.pop(album_key, None)

        task.add_done_callback(cleanup)

    async def _prefetch_pages(self, client, album_id, targets):
        """后台批量补齐；每 10 话合并写一次 metadata。"""
        if self._prefetch_semaphore is None:
            self._prefetch_semaphore = asyncio.Semaphore(2)
        try:
            async with self._prefetch_semaphore:
                cached = self.cache.read_album_page_counts(album_id)
                pending = []
                for position, photo in targets:
                    photo_id = str(getattr(photo, "photo_id", "") or "")
                    if not photo_id:
                        continue
                    if self.photo_page_count(photo) > 0 or cached.get(photo_id):
                        continue
                    pending.append((photo_id, photo, position))
                request_semaphore = asyncio.Semaphore(3)

                async def fetch_one(photo, position):
                    async with request_semaphore:
                        return await self._fetch_page_count(client, photo, position)

                for offset in range(0, len(pending), 10):
                    batch = pending[offset:offset + 10]
                    results = await asyncio.gather(
                        *(
                            fetch_one(photo, position)
                            for _photo_id, photo, position in batch
                        )
                    )
                    fetched = {}
                    indexes = {}
                    for result in results:
                        if not result:
                            continue
                        photo_id, count, position = result
                        fetched[photo_id] = count
                        indexes[photo_id] = position
                    if fetched:
                        self.cache.update_album_page_counts(album_id, fetched, indexes)
                    if offset + 10 < len(pending):
                        await asyncio.sleep(0.2)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.warning(f"后台预取话页数失败（JM{album_id}）: {e}")

    def format_chapter_line(self, photo, index, limit=50):
        """统一 jmv/jmlist 的章节行：第n话 [JM章节id] 漫画原标题（N页）。

        album 列表接口不返回 page_arr，页数未知时不再强行写“页数未知”，
        避免整页列表每行都出现同样的冗余提示。
        """
        position = self.photo_position(photo, index)
        title = self.text.safe_text(getattr(photo, "name", ""), self.settings.convert_title)
        title = title[:limit] if title else ""
        pages = self.photo_page_count(photo)
        if title:
            suffix = f"{title}（{pages}页）" if pages else title
        else:
            suffix = f"（无标题，{pages}页）" if pages else "（无标题）"
        return f"第{position}话 [JM{getattr(photo, 'photo_id', '')}] {suffix}"

    # ========== metadata 落盘 ==========
    def save_target_metadata(self, album, album_id, chapters, album_dir,
                             selected_photos=None, allow_cache_pages=True):
        """把漫画/章节标题写入缓存目录，供打包和缺标题兜底使用

        allow_cache_pages: 整本完整下载时允许用缓存图片数兜底页数；
        页段下载/部分失败时必须关闭，避免把半成品页数写进 metadata（BUG-041）。
        """
        if album_dir is None:
            return
        all_chapters = list(chapters or [])
        if album is not None:
            try:
                expanded = list(album)
                if expanded:
                    all_chapters = expanded
            except Exception:
                pass

        album_id = str(
            album_id or getattr(album, "album_id", "") or ""
        )
        existing = self.cache.read_metadata(album_dir)
        title = str(
            (getattr(album, "name", "") if album is not None else "")
            or existing.get("title", "")
            or ""
        )
        title_display = (
            self.text.safe_text(title, self.settings.convert_title) if title else ""
        )
        authors = self.text_list(
            (getattr(album, "authors", None) if album is not None else None)
            or existing.get("authors", [])
        )
        tags = self.text_list(
            (getattr(album, "tags", None) if album is not None else None)
            or existing.get("tags", [])
        )
        author_display = [
            self.text.safe_text(item, self.settings.convert_author) for item in authors
        ]
        tag_display = [
            self.text.safe_text(item, self.settings.convert_tags) for item in tags
        ]

        existing_chapters = {
            str(item.get("photo_id", "")): item
            for item in (existing.get("chapters", []) or [])
            if isinstance(item, dict)
        }
        chapter_items = []
        for index, photo in enumerate(all_chapters, 1):
            photo_title = str(getattr(photo, "name", "") or "")
            photo_id = str(getattr(photo, "photo_id", "") or "")
            previous = existing_chapters.get(photo_id, {})
            chapter_title_display = (
                self.text.safe_text(photo_title, self.settings.convert_title)
                if photo_title else previous.get("title_display", "")
            )
            item = {
                "photo_id": photo_id,
                "index": index,
                "title": photo_title or previous.get("title", ""),
                "title_display": chapter_title_display,
            }
            if previous.get("page_count") is not None:
                item["page_count"] = previous["page_count"]
            chapter_items.append(item)

        album_data = {
            "schema": 1,
            "album_id": album_id,
            "title": title,
            "title_display": title_display,
            "authors": authors,
            "authors_display": author_display,
            "tags": tags,
            "tags_display": tag_display,
            "chapters": chapter_items,
            "updated_at": datetime.now().isoformat(timespec="seconds"),
        }
        # 先写入专辑信息，章节标题为空时 chapter_display_title 可从
        # 专辑元数据里回退；写入章节元数据后再补全专辑里的标题。
        self.cache.write_metadata(album_dir, album_data)

        if selected_photos is None:
            selected_photos = all_chapters
        seen = set()
        album_items_changed = False
        for photo in selected_photos:
            photo_id = str(getattr(photo, "photo_id", "") or "")
            if not photo_id or photo_id in seen:
                continue
            seen.add(photo_id)
            folder = self.cache.chapter_dir(photo, album_dir)
            if folder is None:
                continue
            index = next(
                (
                    item["index"] for item in chapter_items
                    if item.get("photo_id") == photo_id
                ),
                1,
            )
            chapter_title = self.chapter_display_title(
                photo, index, folder, album_dir
            )
            page_arr = getattr(photo, "page_arr", None)
            page_count = 0
            try:
                if page_arr:
                    page_count = len(page_arr)
            except TypeError:
                page_count = 0
            if page_count <= 0 and not getattr(
                photo, "_page_count_from_cache", False
            ):
                try:
                    page_count = int(getattr(photo, "page_count", 0) or 0)
                except (TypeError, ValueError):
                    page_count = 0
            if page_count <= 0 and allow_cache_pages:
                page_count = len(self.cache.chapter_images(folder))
            if page_count <= 0:
                # BUG-046：本次拿不到可信页数（页段下载/部分失败）时，不能用
                # 「删掉 page_count」表达「未知」——旧 metadata 里的服务端页数
                # 依然可信，删掉会让 chapter_complete 把 10/44 的半成品判成完整。
                # 只有旧值本身缺失时才保持未知。
                try:
                    previous_count = int(
                        self.cache.read_metadata(folder).get("page_count") or 0
                    )
                except (TypeError, ValueError):
                    previous_count = 0
                if previous_count > 0:
                    page_count = previous_count
            raw_chapter_title = str(getattr(photo, "name", "") or "")
            chapter_data = {
                "schema": 1,
                "album_id": album_id,
                "album_title": title,
                "album_title_display": title_display,
                "photo_id": photo_id,
                "index": index,
                "title": raw_chapter_title,
                "title_display": chapter_title,
                "updated_at": datetime.now().isoformat(timespec="seconds"),
            }
            if page_count > 0:
                chapter_data["page_count"] = page_count
            self.cache.write_metadata(folder, chapter_data)
            for item in chapter_items:
                if item.get("photo_id") != photo_id:
                    continue
                if raw_chapter_title:
                    item["title"] = raw_chapter_title
                item["title_display"] = chapter_title
                if page_count > 0:
                    item["page_count"] = page_count
                # 页数未知时保留 item 里原有的 page_count（来自 existing_chapters），
                # 不再 pop：删掉已知的服务端页数会让完整性判断失真（BUG-046）。
                album_items_changed = True
                break

        if album_items_changed:
            album_data["updated_at"] = datetime.now().isoformat(timespec="seconds")
            self.cache.write_metadata(album_dir, album_data)

    # ========== 话序号 ==========
    def known_photo_position(self, photo, folder=None, album_dir=None):
        """只返回可确认的网站话序号；取不到时返回 None。"""
        return self.cache.known_photo_position(photo, folder, album_dir)

    def photo_position(self, photo, fallback=1, folder=None, album_dir=None):
        """取章节在漫画中的网站话序号（1 起），失败时回退到调用方序号。"""
        position = self.known_photo_position(photo, folder, album_dir)
        if position is not None:
            return position
        return max(1, int(fallback or 1))

    def unit_metadata_index(self, unit, folder):
        try:
            index = int(self.cache.read_metadata(folder).get("index") or unit.index)
            return index if index > 0 else unit.index
        except Exception:
            return unit.index

    # ========== 信息页文案 ==========
    def album_info_text(self, album, album_id, album_dir, chapter_entries):
        """生成放进 ZIP 的可读漫画信息文件"""
        metadata = self.cache.read_metadata(album_dir)
        title = self.album_display_title(album, album_dir) or f"JM{album_id}"
        authors = self.text_list(
            (getattr(album, "authors", None) if album is not None else None)
            or metadata.get("authors", [])
        )
        tags = self.text_list(
            (getattr(album, "tags", None) if album is not None else None)
            or metadata.get("tags", [])
        )
        lines = [
            "漫画信息",
            f"标题：{title}",
            f"ID：JM{album_id}",
        ]
        if authors:
            lines.append("作者：" + "、".join(
                self.text.safe_text(item, self.settings.convert_author) for item in authors
            ))
        if tags:
            lines.append("标签：" + "、".join(
                self.text.safe_text(item, self.settings.convert_tags) for item in tags
            ))
        lines.append("")
        lines.append("本次包含：")
        if not chapter_entries:
            lines.append("- 无可用话")
        for unit, folder, _images in chapter_entries:
            chapter_index = self.unit_metadata_index(unit, folder)
            chapter_title = self.chapter_display_title(
                unit.photo, chapter_index, folder, album_dir
            )
            page_suffix = (
                f"（第{unit.start}-{unit.end}页）" if unit.partial else ""
            )
            photo_id = getattr(unit.photo, "photo_id", chapter_index)
            lines.append(
                f"- 第{chapter_index}话 {chapter_title}{page_suffix}  [JM{photo_id}]"
            )
        return "\n".join(lines).rstrip() + "\n"

    def album_cover_text(self, album, album_id, album_dir, chapter_entries):
        """PDF 首页封面用的精简信息，避免章节过多时溢出"""
        metadata = self.cache.read_metadata(album_dir)
        title = self.album_display_title(album, album_dir) or f"JM{album_id}"
        authors = self.text_list(
            (getattr(album, "authors", None) if album is not None else None)
            or metadata.get("authors", [])
        )
        tags = self.text_list(
            (getattr(album, "tags", None) if album is not None else None)
            or metadata.get("tags", [])
        )
        indexes = [
            self.unit_metadata_index(unit, folder)
            for unit, folder, _images in chapter_entries
        ]
        lines = [title, f"JM{album_id}"]
        if authors:
            lines.append("作者：" + "、".join(
                self.text.safe_text(item, self.settings.convert_author) for item in authors
            ))
        if tags:
            lines.append("标签：" + "、".join(
                self.text.safe_text(item, self.settings.convert_tags) for item in tags
            ))
        if indexes:
            index_text = format_index_token(indexes)
            lines.append(f"本次包含：第{index_text}话（共{len(set(indexes))}话）")
            partial_entries = [
                entry for entry in chapter_entries if entry[0].partial
            ]
            if partial_entries:
                lines.append("含页段：" + "、".join(
                    f"第{self.unit_metadata_index(unit, folder)}话 "
                    f"{unit.start}-{unit.end}页"
                    for unit, folder, _images in partial_entries[:6]
                ))
        return "\n".join(lines)

    def pdf_metadata(self, album, album_id, album_dir, chapter_entries):
        metadata = self.cache.read_metadata(album_dir)
        title = self.album_display_title(album, album_dir) or f"JM{album_id}"
        authors = self.text_list(
            (getattr(album, "authors", None) if album is not None else None)
            or metadata.get("authors", [])
        )
        tags = self.text_list(
            (getattr(album, "tags", None) if album is not None else None)
            or metadata.get("tags", [])
        )
        indexes = [
            self.unit_metadata_index(unit, folder)
            for unit, folder, _images in chapter_entries
        ]
        result = {
            "title": title,
            "subject": f"JM{album_id}"
            + (f" 第{format_index_token(indexes)}话" if indexes else ""),
        }
        if authors:
            result["author"] = "、".join(
                self.text.safe_text(item, self.settings.convert_author) for item in authors
            )
        if tags:
            result["keywords"] = "、".join(
                self.text.safe_text(item, self.settings.convert_tags) for item in tags
            )
        return result

    # ========== 章节 ID 误当漫画 ID 的畸形数据 ==========
    @staticmethod
    def looks_like_chapter_album(album) -> bool:
        """识别上游把章节 ID 当漫画 ID 返回的畸形 album 对象。

        优先用 2.7.10 新增的 ``series_id``：本子自身的 ``series_id`` 等于
        ``album_id``（或为 "0"），章节 ID 的 ``series_id`` 则是父本子 ID。

        ``series_id`` 缺失时（HTML 客户端、旧版库）退回旧特征：API 对章节 ID
        会返回 name=zip 文件名、authors/tags=['filename'] 且章节列表为父漫画的
        畸形数据；部分章节 ID（如 1236387）的 authors/tags 为空，但首项
        photo_id 会变成父漫画 ID。这些特征都用于提前给出可操作提示，避免
        jmv/jmlist 展示错乱字段。
        """
        if album is None:
            return False
        album_id = str(getattr(album, "album_id", "") or "").strip()
        series_id = str(getattr(album, "series_id", "") or "").strip()
        if series_id.isdigit() and album_id and series_id not in ("0", album_id):
            return True

        authors = getattr(album, "authors", []) or []
        tags = getattr(album, "tags", []) or []
        if isinstance(authors, str):
            authors = [authors]
        if isinstance(tags, str):
            tags = [tags]
        authors = [str(x).strip().lower() for x in authors]
        tags = [str(x).strip().lower() for x in tags]
        if (authors and all(x == "filename" for x in authors)) or (
            tags and all(x == "filename" for x in tags)
        ):
            return True

        try:
            first = next(iter(album))
        except (TypeError, StopIteration):
            return False
        first_id = str(getattr(first, "photo_id", "") or "").strip()
        return bool(album_id and first_id and first_id != album_id)

    @staticmethod
    def chapter_album_parent_id(album, album_id) -> str:
        """提取章节所属的父漫画 ID。

        优先用 ``series_id``（2.7.10+），缺失时退回旧逻辑：API 返回的畸形章节
        album 里，第一项通常是父漫画的占位章节，其 photo_id 就是父漫画ID
        （例如 275013 的首项 photo_id=43164）。
        """
        series_id = str(getattr(album, "series_id", "") or "").strip()
        if series_id.isdigit() and series_id not in ("0", str(album_id)):
            return series_id
        try:
            first = next(iter(album))
        except (TypeError, StopIteration):
            return ""
        candidate = str(getattr(first, "photo_id", "") or "").strip()
        if candidate.isdigit() and candidate != str(album_id):
            return candidate
        return ""

    async def resolve_chapter_album_parent(self, client, album, album_id) -> str:
        """优先从 album 首项取父漫画ID，失败时用 photo 详情兜底"""
        parent_id = self.chapter_album_parent_id(album, album_id)
        if parent_id:
            return parent_id
        try:
            photo = await asyncio.to_thread(client.get_photo_detail, album_id)
        except Exception:
            return ""
        parent_id = str(getattr(photo, "album_id", "") or "").strip()
        if parent_id.isdigit() and parent_id != str(album_id):
            return parent_id
        return ""
