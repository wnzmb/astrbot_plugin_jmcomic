"""收藏夹：收藏状态、列表渲染、CSV 收集/写入与导出。"""

import asyncio
import csv
import math
import time

from astrbot.api import logger
import astrbot.api.message_components as Comp


class FavoritesService:
    # 上游收藏夹固定每页 20 条（JmModuleConfig.PAGE_SIZE_FAVORITE）
    PAGE_SIZE = 20
    UNGROUPED_CACHE_TTL = 60

    def __init__(self, settings, client, text, messaging, quota):
        self.settings = settings
        self.client = client
        self.text = text
        self.messaging = messaging
        self.quota = quota
        # API 未分组差集结果：(时间戳, [(aid, title, tags)])
        self._ungrouped_cache = None

    def clear_client_cache(self, client):
        """收藏状态是 toggle 接口，写操作后必须清缓存。

        同时清掉 API 未分组差集缓存，避免移动/增删后 60 秒内看到旧分组。
        """
        self._ungrouped_cache = None
        try:
            cache = client.get_cache_dict()
            if cache:
                cache.clear()
        except Exception:
            pass

    async def _call(self, client, method_name, *args, **kwargs):
        """调用客户端方法；遇到 401/登录失败时刷新登录态或切换域名后重试。

        2.7.15 起收藏夹读取对登录态很敏感：多域名客户端可能命中不认当前
        cookies 的节点，表现为 AuthExpiredException。先刷新登录态，仍失败
        再切换域名，避免一次坏节点就返回「請先登入會員」。
        """
        last_exc = None
        for attempt in range(3):
            try:
                method = getattr(client, method_name)
                return await asyncio.to_thread(method, *args, **kwargs)
            except Exception as e:
                last_exc = e
                if not self.client.is_auth_error(e):
                    raise
                if attempt == 0:
                    client = await asyncio.to_thread(self.client.refresh_client)
                elif await asyncio.to_thread(self.client.failover_domain):
                    client = await asyncio.to_thread(self.client.refresh_client)
                else:
                    raise
        raise last_exc

    def _username(self):
        """2.7.15 起收藏夹读取需要携带用户名，否则站点按匿名拒绝。"""
        try:
            return self.client.configured_username() or ""
        except Exception:
            return ""

    async def fetch_folder(self, client, page=1, folder_id='0'):
        """读取一页收藏夹，供 /jmfav 列表使用。"""
        return await self._call(
            client,
            'favorite_folder',
            page,
            folder_id=folder_id,
            username=self._username(),
        )

    async def add_favorite(self, client, album_id, folder_id='0'):
        return await self._call(client, 'add_favorite_album', album_id, folder_id=folder_id)

    async def delete_favorite(self, client, album_id, folder_id='0'):
        return await self._call(client, 'delete_favorite_album', album_id, folder_id=folder_id)

    # ---------- 2.7.15 收藏夹管理（新建/重命名/删除/移动） ----------
    async def create_folder(self, client, name):
        return await self._call(
            client, "create_favorite_folder", name, username=self._username()
        )

    async def rename_folder(self, client, folder_id, name):
        return await self._call(
            client,
            "rename_favorite_folder",
            folder_id,
            name,
            username=self._username(),
        )

    async def delete_folder(self, client, folder_id):
        return await self._call(
            client,
            "delete_favorite_folder",
            folder_id,
            username=self._username(),
        )

    async def move_album_to_folder(self, client, album_id, folder_id):
        return await self._call(
            client,
            "move_favorite_album",
            album_id,
            folder_id,
            username=self._username(),
        )

    async def favorite_state(self, client, album_id):
        """返回 (是否已收藏, 漫画详情)"""
        self.clear_client_cache(client)
        album = await self._call(client, 'get_album_detail', album_id)
        return bool(getattr(album, 'is_favorite', False)), album

    def _client_kind(self):
        return str(getattr(self.settings, "client_type", "api") or "api").lower()

    def _is_api(self):
        return self._client_kind() == "api"

    @staticmethod
    def collect_items(client, folder_id, username=''):
        """同步翻完一个收藏分组的全部分页，返回 [(aid, title, tags)]。"""
        items = []
        seen = set()
        for page in client.favorite_folder_gen(
            folder_id=folder_id, username=username
        ):
            for aid, item_title, tags in page.iter_id_title_tag():
                aid = str(aid)
                if aid in seen:
                    continue
                seen.add(aid)
                items.append((aid, item_title, list(tags or [])))
        return items

    async def _collect_items_async(self, client, folder_id):
        """带鉴权重试的全量收集，返回 (可能已刷新的 client, items)。"""
        last_exc = None
        for attempt in range(3):
            try:
                items = await asyncio.to_thread(
                    self.collect_items, client, folder_id, self._username()
                )
                return client, items
            except Exception as e:
                last_exc = e
                if not self.client.is_auth_error(e):
                    raise
                if attempt == 0:
                    client = await asyncio.to_thread(self.client.refresh_client)
                elif await asyncio.to_thread(self.client.failover_domain):
                    client = await asyncio.to_thread(self.client.refresh_client)
                else:
                    raise
        raise last_exc

    async def folder_ids(self, client):
        """当前真实文件夹 FID 列表（去重、过滤 0）。"""
        page = await self.fetch_folder(client, 1, "0")
        fids = []
        seen = set()
        for fid, _name in page.iter_folder_id_name():
            fid = str(fid)
            if fid == "0" or fid in seen:
                continue
            seen.add(fid)
            fids.append(fid)
        return fids

    async def ungrouped_items(self, client):
        """API 未分组 = 全部收藏 − 各文件夹内容；结果缓存 60 秒。

        API 的 folder_id=0 返回全部，无法直接筛未分组，只能差集。全部与
        每个夹都必须翻完页，否则夹内 >20 本时会漏算。
        """
        now = time.monotonic()
        if (
            self._ungrouped_cache is not None
            and now - self._ungrouped_cache[0] <= self.UNGROUPED_CACHE_TTL
        ):
            return self._ungrouped_cache[1]

        client, all_items = await self._collect_items_async(client, "0")
        fids = await self.folder_ids(client)
        grouped = set()
        for fid in fids:
            client, items = await self._collect_items_async(client, fid)
            grouped.update(str(aid) for aid, _t, _tags in items)
        ungrouped = [
            item for item in all_items if str(item[0]) not in grouped
        ]
        self._ungrouped_cache = (now, ungrouped)
        return ungrouped

    def _format_items(self, items, start=0):
        lines = []
        for offset, (aid, item_title, tags) in enumerate(items):
            item_title = self.text.safe_text(
                item_title, self.settings.convert_title
            )
            tags = [
                self.text.safe_text(t, self.settings.convert_tags) for t in tags
            ]
            safe_tags = tags[:3]
            tag_str = f" [{', '.join(safe_tags)}]" if safe_tags else ""
            lines.append(
                f"{start + offset + 1}. [JM{aid}] {item_title}{tag_str}"
            )
        return lines

    async def _render_ungrouped_api(self, client, title, page):
        items = await self.ungrouped_items(client)
        total = len(items)
        total_pages = max(1, math.ceil(total / self.PAGE_SIZE)) if total else 1
        if page > total_pages:
            return (
                f"{title}：第{page}页没有更多了"
                f"（共{total}本，最多{total_pages}页）"
            )
        if not items:
            return f"{title}：空"
        start = (page - 1) * self.PAGE_SIZE
        chunk = items[start:start + self.PAGE_SIZE]
        reply = (
            f"{title}（共{total}本，第{page}/{total_pages}页）：\n\n"
            + "\n".join(self._format_items(chunk, start))
        )
        if page < total_pages:
            reply += f"\n\n下一页：/jmfav list 0 {page + 1}"
        reply += "\n\n/jmv <id> 查详情，/jm <id> 下载"
        return reply

    async def render_favorites(self, client, folder_id='0', title='⭐ 当前收藏',
                               limit=PAGE_SIZE, page=1):
        """渲染收藏夹内容；page 从 1 起，每页固定 20 本（上游页大小）。"""
        page = max(1, int(page or 1))
        folder_id = str(folder_id)
        if self._is_api() and folder_id == "0":
            return await self._render_ungrouped_api(client, title, page)

        page_obj = await self.fetch_folder(client, page, folder_id)
        try:
            total = int(getattr(page_obj, 'total', 0) or 0)
        except (TypeError, ValueError):
            total = 0
        items = list(page_obj.iter_id_title_tag())

        # HTML 的 folder=0 页面 total 仍是「全部收藏」数，与未分组内容不符；
        # 该场景不展示总数/总页数，用「本页是否满 20 本」推断下一页。
        if not self._is_api() and folder_id == "0":
            # HTML 的 total 是「全部收藏」数，只能当页数上界；超出上界直接拒绝，
            # 避免上游把越界页 clamp 回第一页后重复展示。
            total_pages_upper = (
                max(1, math.ceil(total / self.PAGE_SIZE)) if total else 1
            )
            if total and page > total_pages_upper:
                return (
                    f"{title}：第{page}页没有更多了"
                    f"（全部收藏共{total}本，最多{total_pages_upper}页）"
                )
            if page > 1 and items:
                # 镜像站对越界页可能返回第一页内容（clamp）；首条/整页相同即判越界。
                first_page = await self.fetch_folder(client, 1, folder_id)
                first_ids = [
                    str(aid) for aid, _title, _tags in first_page.iter_id_title_tag()
                ]
                page_ids = [str(aid) for aid, _title, _tags in items]
                if first_ids and page_ids == first_ids:
                    return f"{title}：第{page}页没有更多了"
            if not items:
                if page > 1:
                    return f"{title}：第{page}页没有更多了"
                return f"{title}：空"
            start = (page - 1) * self.PAGE_SIZE
            lines = self._format_items(items[:self.PAGE_SIZE], start)
            reply = f"{title}（本页 {len(lines)} 本）：\n\n" + "\n".join(lines)
            if len(items) >= self.PAGE_SIZE:
                reply += f"\n\n下一页：/jmfav list 0 {page + 1}"
            reply += "\n\n/jmv <id> 查详情，/jm <id> 下载"
            return reply

        total_pages = max(1, math.ceil(total / self.PAGE_SIZE)) if total else 1
        if page > total_pages:
            return (
                f"{title}：第{page}页没有更多了"
                f"（共{total}本，最多{total_pages}页）"
            )
        if not items:
            return f"{title}：空"

        start = (page - 1) * self.PAGE_SIZE
        chunk = items[:self.PAGE_SIZE]
        reply = (
            f"{title}（共{total}本，第{page}/{total_pages}页）：\n\n"
            + "\n".join(self._format_items(chunk, start))
        )
        if page < total_pages:
            reply += f"\n\n下一页：/jmfav list {folder_id} {page + 1}"
        reply += "\n\n/jmv <id> 查详情，/jm <id> 下载"
        return reply

    @staticmethod
    def collect_rows(client, folder_id, username=''):
        """同步收集收藏夹全部条目，供 asyncio.to_thread 调用。"""
        rows = []
        seen = set()
        for page in client.favorite_folder_gen(
            folder_id=folder_id, username=username
        ):
            for aid, extra in page.content:
                aid = str(aid)
                if aid in seen:
                    continue
                seen.add(aid)
                rows.append((
                    aid,
                    str(extra.get('author', '') or ''),
                    str(extra.get('name', '') or ''),
                ))
        return rows

    async def collect_rows_async(self, client, folder_id):
        """异步收集收藏夹；401/登录失败时刷新登录态或切换域名后重试。"""
        username = self._username()
        last_exc = None
        for attempt in range(3):
            try:
                return await asyncio.to_thread(
                    self.collect_rows, client, folder_id, username
                )
            except Exception as e:
                last_exc = e
                if not self.client.is_auth_error(e):
                    raise
                if attempt == 0:
                    client = await asyncio.to_thread(self.client.refresh_client)
                elif await asyncio.to_thread(self.client.failover_domain):
                    client = await asyncio.to_thread(self.client.refresh_client)
                else:
                    raise
        raise last_exc

    @staticmethod
    def write_csv(path, rows):
        """写 CSV；utf-8-sig 方便 Windows Excel 直接打开。"""
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open('w', encoding='utf-8-sig', newline='') as f:
            writer = csv.writer(f)
            writer.writerow(['id', 'author', 'name'])
            writer.writerows(rows)

    async def export(self, event, folder_id: str):
        """导出收藏夹为 CSV 文件（仅号主，无加密）。"""
        try:
            client = await self.client.get_client_async()
            if not self.client.configured_username():
                yield self.messaging.plain(event, "⚠️ 未配置登录账号，无法使用收藏夹功能")
                return

            folder_name = "全部"
            if folder_id != "0":
                folder_name = f"收藏夹{folder_id}"
                try:
                    page = await self._call(
                        client,
                        'favorite_folder',
                        1,
                        username=self._username(),
                    )
                    for fid, fname in page.iter_folder_id_name():
                        if str(fid) == str(folder_id):
                            folder_name = fname or folder_name
                            break
                except Exception as e:
                    logger.warning(f"读取收藏夹名称失败: {e}")

            yield self.messaging.plain(event, f"📤 正在读取收藏夹「{folder_name}」...")
            rows = await self.collect_rows_async(client, folder_id)
            if not rows:
                yield self.messaging.plain(event, f"ℹ️ 收藏夹「{folder_name}」为空，没有可导出的内容")
                return

            export_dir = self.settings.data_dir / "exports"
            safe_name = self.text.safe_filename(folder_name or f"收藏夹{folder_id}")
            output_path = export_dir / f"JM收藏夹_{folder_id}_{safe_name}.csv"
            await asyncio.to_thread(self.write_csv, output_path, rows)

            size_kb = max(1, math.ceil(output_path.stat().st_size / 1024))
            await self.quota.record_file_send_async()
            yield self.messaging.chain(event, [
                Comp.Plain(f"📎 {output_path.name} ({size_kb}KB，共{len(rows)}本)\n"),
                Comp.File(file=str(output_path), name=output_path.name),
            ])
            output_path.unlink(missing_ok=True)
            await asyncio.sleep(self.settings.send_interval)
            yield self.messaging.plain(event, f"✅ 已导出收藏夹「{folder_name}」，共 {len(rows)} 本")
        except Exception as e:
            yield self.messaging.plain(event, self.client.handle_exception(e, "导出收藏夹"))
