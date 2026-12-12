"""收藏夹：收藏状态、列表渲染、CSV 收集/写入与导出。"""

import asyncio
import csv
import math

from astrbot.api import logger
import astrbot.api.message_components as Comp


class FavoritesService:
    def __init__(self, settings, client, text, messaging, quota):
        self.settings = settings
        self.client = client
        self.text = text
        self.messaging = messaging
        self.quota = quota

    @staticmethod
    def clear_client_cache(client):
        """收藏状态是 toggle 接口，操作前后必须清缓存，避免 is_favorite 读到旧值"""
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

    async def group_summary(self, client, folder_id, title, limit=5):
        """渲染一个收藏分组的摘要：总数 + 前 N 本 + 剩余提示。

        `folder_id='0'` 的语义按客户端区分：HTML 是「未分组」，
        API 是「全部」，由调用方传入对应标题。
        """
        page = await self._call(
            client,
            'favorite_folder',
            1,
            folder_id=folder_id,
            username=self._username(),
        )
        try:
            total = int(getattr(page, 'total', 0) or 0)
        except (TypeError, ValueError):
            total = 0
        items = list(page.iter_id_title_tag())
        if not items:
            return f"📁 {title}（共{total}本）：空"

        results = []
        for i, (aid, item_title, tags) in enumerate(items[:limit]):
            item_title = self.text.safe_text(item_title, self.settings.convert_title)
            tags = [self.text.safe_text(t, self.settings.convert_tags) for t in tags]
            safe_tags = tags[:3]
            tag_str = f" [{', '.join(safe_tags)}]" if safe_tags else ""
            results.append(f"  {i + 1}. [JM{aid}] {item_title}{tag_str}")

        body = f"📁 {title}（共{total}本）\n" + "\n".join(results)
        shown = len(results)
        if total > shown:
            body += f"\n  …还有 {total - shown} 本，/jmfav {folder_id} 查看"
        return body

    async def render_favorites(self, client, folder_id='0', title='⭐ 当前收藏',
                               limit=10, page=1):
        """渲染收藏夹内容；page 为 1 起的页码，limit 为每页条数。"""
        page = max(1, int(page or 1))
        limit = max(1, int(limit or 10))
        page_obj = await self._call(
            client,
            'favorite_folder',
            page,
            folder_id=folder_id,
            username=self._username(),
        )
        try:
            total = int(getattr(page_obj, 'total', 0) or 0)
        except (TypeError, ValueError):
            total = 0
        items = list(page_obj.iter_id_title_tag())
        total_pages = max(1, math.ceil(total / limit)) if total else 1
        if page > total_pages:
            return (
                f"{title}：第{page}页没有更多了"
                f"（共{total}本，最多{total_pages}页）"
            )
        if not items:
            return f"{title}：空"

        results = []
        for i, (aid, item_title, tags) in enumerate(items[:limit]):
            item_title = self.text.safe_text(item_title, self.settings.convert_title)
            tags = [self.text.safe_text(t, self.settings.convert_tags) for t in tags]
            safe_tags = tags[:3]
            tag_str = f" [{', '.join(safe_tags)}]" if safe_tags else ""
            global_index = (page - 1) * limit + i + 1
            results.append(f"{global_index}. [JM{aid}] {item_title}{tag_str}")

        reply = (
            f"{title}（共{total}本，第{page}/{total_pages}页）：\n\n"
            + "\n".join(results)
        )
        if page < total_pages:
            reply += f"\n\n下一页：/jmfav {folder_id} {page + 1}"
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
