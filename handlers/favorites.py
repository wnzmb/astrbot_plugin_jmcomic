"""收藏夹增删查与 CSV 导出确认。"""

import math
import re
import time

from astrbot.api import logger
from astrbot.api.event import AstrMessageEvent


class FavoritesHandler:
    def __init__(self, settings, access, client, selection, favorites, text, state, messaging):
        self.settings = settings
        self.access = access
        self.client = client
        self.selection = selection
        self.favorites = favorites
        self.text = text
        self.state = state
        self.messaging = messaging

    async def handle(self, event: AstrMessageEvent):
        """收藏夹功能：
        /jmfav → 查看收藏夹文件夹列表
        /jmfav <文件夹id> → 查看文件夹里的内容
        /jmfav add <漫画id> → 把漫画加入收藏夹
        /jmfav del <漫画id> → 从收藏夹移除
        /jmfav mk <名称> → 新建收藏夹
        /jmfav rename <文件夹id> <新名称> → 重命名收藏夹
        /jmfav rm <文件夹id> → 删除空收藏夹（二次确认）
        /jmfav mv <漫画id> <文件夹id> → 把已收藏的漫画移动到文件夹
        /jmfav export [文件夹id] → 导出收藏夹 CSV（confirm_timeout 内二次确认）
        """
        if not self.access.check_permission(event):
            yield self.messaging.plain(event, self.access.permission_denied_text(event))
            return
        if not self.access.is_owner(event):
            yield self.messaging.plain(event, self.access.owner_required_text())
            return
        args = event.message_str.split()

        operation = args[1].lower() if len(args) >= 2 else ""
        folder_name = ""
        folder_id = ""
        move_album_id = ""
        if operation in ("add", "del"):
            if len(args) != 3:
                yield self.messaging.plain(event,
                    f"用法：/jmfav {operation} <漫画id>\n"
                    "示例：/jmfav add 123456"
                )
                return
            _, album_id = self.selection.normalize_target(args[2])
            if not album_id.isdigit() or int(album_id) <= 0:
                yield self.messaging.plain(event, f"❌ 漫画ID必须是大于 0 的数字：{args[2]}")
                return
        elif operation in ("mk", "new", "create"):
            if len(args) < 3:
                yield self.messaging.plain(event, "用法：/jmfav mk <名称>\n示例：/jmfav mk 收藏分类A")
                return
            folder_name = " ".join(args[2:]).strip()
            if not folder_name:
                yield self.messaging.plain(event, "❌ 收藏夹名称不能为空")
                return
            if len(folder_name) > 50:
                yield self.messaging.plain(event, "❌ 收藏夹名称最多 50 个字符")
                return
        elif operation in ("rename", "ren"):
            if len(args) < 4:
                yield self.messaging.plain(event, "用法：/jmfav rename <文件夹id> <新名称>")
                return
            if not re.fullmatch(r"\d+", args[2]) or int(args[2]) <= 0:
                yield self.messaging.plain(event, f"❌ 文件夹ID必须是大于 0 的数字：{args[2]}")
                return
            folder_id = str(int(args[2]))
            folder_name = " ".join(args[3:]).strip()
            if not folder_name:
                yield self.messaging.plain(event, "❌ 收藏夹名称不能为空")
                return
        elif operation == "rm":
            if len(args) != 3:
                yield self.messaging.plain(event, "用法：/jmfav rm <文件夹id>\n注意：服务端只允许删除空收藏夹")
                return
            if not re.fullmatch(r"\d+", args[2]) or int(args[2]) <= 0:
                yield self.messaging.plain(event, f"❌ 文件夹ID必须是大于 0 的数字：{args[2]}")
                return
            folder_id = str(int(args[2]))
        elif operation in ("mv", "move"):
            if len(args) != 4:
                yield self.messaging.plain(event, "用法：/jmfav mv <漫画id> <文件夹id>")
                return
            _, move_album_id = self.selection.normalize_target(args[2])
            if not move_album_id.isdigit() or int(move_album_id) <= 0:
                yield self.messaging.plain(event, f"❌ 漫画ID必须是大于 0 的数字：{args[2]}")
                return
            if not re.fullmatch(r"\d+", args[3]) or int(args[3]) <= 0:
                yield self.messaging.plain(event, f"❌ 文件夹ID必须是大于 0 的数字：{args[3]}")
                return
            folder_id = str(int(args[3]))
        elif operation == "export":
            if len(args) > 3:
                yield self.messaging.plain(event,
                    "用法：/jmfav export [文件夹id]\n"
                    "不带文件夹id时导出“全部”收藏"
                )
                return
            folder_id = "0"
            if len(args) == 3:
                token = args[2]
                if not re.fullmatch(r"\d+", token):
                    yield self.messaging.plain(event, f"❌ 文件夹ID必须是数字：{token}")
                    return
                folder_id = str(int(token))

            # 二次确认：首次输入只提示，confirm_timeout 内再次输入相同命令才真正导出
            confirm_timeout = max(
                1, int(getattr(self.settings, "confirm_timeout", 30) or 30)
            )
            user_key = (str(event.get_sender_id()), event.unified_msg_origin)
            action_key = f"export:{folder_id}"
            key = (*user_key, action_key)
            now = time.monotonic()
            self.state.pending_exports = {
                k: v for k, v in self.state.pending_exports.items()
                if now - v <= confirm_timeout
                and not (
                    k[0] == user_key[0]
                    and k[1] == user_key[1]
                    and k[2] != action_key
                )
            }
            command_text = "/jmfav export"
            if len(args) == 3:
                command_text += f" {args[2]}"
            if key not in self.state.pending_exports:
                self.state.pending_exports[key] = now
                yield self.messaging.plain(event,
                    f"⚠️ 即将导出收藏夹 [ID:{folder_id}] 为 CSV 文件。\n"
                    "导出会把账号收藏数据写入文件并发送到当前会话，请确认不是误触。\n"
                    f"请在 {confirm_timeout} 秒内再次输入完全相同的命令确认：\n{command_text}"
                )
                return
            self.state.pending_exports.pop(key, None)
            async for item in self.favorites.export(event, folder_id):
                yield item
            return
        elif operation == "list":
            if len(args) > 3:
                yield self.messaging.plain(event, "用法：/jmfav list [页码]")
                return
            page = 1
            if len(args) == 3:
                if not args[2].isdigit() or int(args[2]) <= 0:
                    yield self.messaging.plain(event, "❌ 页码必须是大于 0 的整数")
                    return
                page = int(args[2])
            try:
                client = await self.client.get_client_async()
                yield self.messaging.plain(
                    event, await self._render_folder_list_page(client, page)
                )
            except Exception as e:
                yield self.messaging.plain(
                    event, self.client.handle_exception(e, "读取收藏夹列表")
                )
            return
        elif len(args) >= 2:
            if len(args) > 2:
                yield self.messaging.plain(event, "用法：/jmfav [文件夹id]\n文件夹ID只能填一个")
                return
            folder_token = args[1]
            if not re.fullmatch(r"\d+", folder_token):
                yield self.messaging.plain(event,
                    f"❌ 无法识别的收藏夹参数：{folder_token}\n"
                    "用法：/jmfav | /jmfav <文件夹id> | /jmfav add <漫画id> | "
                    "/jmfav del <漫画id> | /jmfav export [文件夹id]"
                )
                return
            if int(folder_token) < 0:
                yield self.messaging.plain(event, "❌ 文件夹ID不能是负数")
                return

        if operation == "rm":
            confirm_timeout = max(
                1, int(getattr(self.settings, "confirm_timeout", 30) or 30)
            )
            now = time.monotonic()
            user_key = (str(event.get_sender_id()), event.unified_msg_origin)
            key = (*user_key, f"folder-rm:{folder_id}")
            self.state.pending_folder_ops = {
                k: v for k, v in self.state.pending_folder_ops.items()
                if now - v <= confirm_timeout
            }
            if key not in self.state.pending_folder_ops:
                self.state.pending_folder_ops[key] = now
                yield self.messaging.plain(event,
                    f"⚠️ 即将删除收藏夹 [ID:{folder_id}]。\n"
                    "服务端只允许删除空收藏夹，删除后不可恢复。\n"
                    f"请在 {confirm_timeout} 秒内再次输入完全相同的命令确认：\n"
                    f"/jmfav rm {folder_id}"
                )
                return
            self.state.pending_folder_ops.pop(key, None)

        try:
            client = await self.client.get_client_async()

            # 登录用户名：优先 option.auth（2.7.11+），兼容旧版 login 插件配置
            username = self.client.configured_username()

            if not username:
                yield self.messaging.plain(event, "⚠️ 未配置登录账号，无法使用收藏夹功能")
                return

            # /jmfav mk / rename / rm / mv — jmcomic 2.7.15 收藏夹管理
            if operation in ("mk", "new", "create"):
                if not hasattr(client, "create_favorite_folder"):
                    yield self.messaging.plain(event,
                        "⚠️ 当前 jmcomic 版本不支持新建收藏夹，请升级到 2.7.15+"
                    )
                    return
                await self.favorites.create_folder(client, folder_name)
                self.favorites.clear_client_cache(client)
                yield self.messaging.plain(event,
                    f"✅ 已新建收藏夹「{folder_name}」（新文件夹 ID 见下方列表）"
                    "\n\n" + await self._render_folders(client)
                )
                return

            if operation in ("rename", "ren"):
                if not hasattr(client, "rename_favorite_folder"):
                    yield self.messaging.plain(event,
                        "⚠️ 当前 jmcomic 版本不支持重命名收藏夹，请升级到 2.7.15+"
                    )
                    return
                conflict = await self._rename_conflict(
                    client, folder_id, folder_name
                )
                if conflict:
                    yield self.messaging.plain(event, conflict)
                    return
                await self.favorites.rename_folder(client, folder_id, folder_name)
                self.favorites.clear_client_cache(client)
                yield self.messaging.plain(event,
                    f"✅ 收藏夹 [ID:{folder_id}] 已重命名为「{folder_name}」"
                    "\n\n" + await self._render_folders(client)
                )
                return

            if operation == "rm":
                if not hasattr(client, "delete_favorite_folder"):
                    yield self.messaging.plain(event,
                        "⚠️ 当前 jmcomic 版本不支持删除收藏夹，请升级到 2.7.15+"
                    )
                    return
                await self.favorites.delete_folder(client, folder_id)
                self.favorites.clear_client_cache(client)
                yield self.messaging.plain(event,
                    f"✅ 已删除收藏夹 [ID:{folder_id}]"
                    "\n\n" + await self._render_folders(client)
                )
                return

            if operation in ("mv", "move"):
                if not hasattr(client, "move_favorite_album"):
                    yield self.messaging.plain(event,
                        "⚠️ 当前 jmcomic 版本不支持移动收藏，请升级到 2.7.15+"
                    )
                    return
                is_fav, _album = await self.favorites.favorite_state(client, move_album_id)
                if not is_fav:
                    yield self.messaging.plain(event,
                        f"ℹ️ JM{move_album_id} 尚未收藏，请先 /jmfav add {move_album_id}"
                    )
                    return
                folder_name = await self._folder_name(client, folder_id)
                folder_label = (
                    f"[ID:{folder_id}] {folder_name}"
                    if folder_name else f"[ID:{folder_id}]"
                )
                await self.favorites.move_album_to_folder(
                    client, move_album_id, folder_id
                )
                self.favorites.clear_client_cache(client)
                # 移动后直接展示目标文件夹里有什么
                contents = await self.favorites.render_favorites(
                    client, folder_id, f"⭐ 收藏夹 {folder_label}", 20
                )
                yield self.messaging.plain(event,
                    f"✅ 已把 JM{move_album_id} 移动到收藏夹 {folder_label}"
                    "\n\n" + contents
                )
                return

            # /jmfav add <id> — 添加收藏（仅API客户端支持）
            if len(args) >= 3 and args[1].lower() == 'add':
                if self.settings.client_type != 'api':
                    yield self.messaging.plain(event, "⚠️ 添加收藏仅支持 API 客户端，请在插件配置中将客户端类型改为 api")
                    return
                _, album_id = self.selection.normalize_target(args[2])
                is_fav, _album = await self.favorites.favorite_state(client, album_id)
                if is_fav:
                    message = f"ℹ️ JM{album_id} 已经在收藏夹里了"
                else:
                    await self.favorites.add_favorite(client, album_id)
                    self.favorites.clear_client_cache(client)
                    message = f"✅ 已收藏 JM{album_id}"
                try:
                    message += "\n\n" + await self.favorites.render_favorites(client, '0')
                except Exception as list_err:
                    logger.warning(f"刷新收藏夹失败: {list_err}")
                yield self.messaging.plain(event, message)
                return

            # /jmfav del <id> — 删除收藏（仅API客户端支持，且需jmcomic较新版本）
            if len(args) >= 3 and args[1].lower() == 'del':
                if self.settings.client_type != 'api':
                    yield self.messaging.plain(event, "⚠️ 移除收藏仅支持 API 客户端，请在插件配置中将客户端类型改为 api")
                    return
                if not hasattr(client, 'delete_favorite_album'):
                    yield self.messaging.plain(event, "⚠️ 当前 jmcomic 版本不支持移除收藏，请升级 jmcomic 到最新版本")
                    return
                _, album_id = self.selection.normalize_target(args[2])
                is_fav, _album = await self.favorites.favorite_state(client, album_id)
                if not is_fav:
                    message = f"ℹ️ JM{album_id} 本来就不在收藏夹里，无需移除"
                else:
                    await self.favorites.delete_favorite(client, album_id)
                    self.favorites.clear_client_cache(client)
                    message = f"✅ 已移除收藏 JM{album_id}"
                try:
                    message += "\n\n" + await self.favorites.render_favorites(client, '0')
                except Exception as list_err:
                    logger.warning(f"刷新收藏夹失败: {list_err}")
                yield self.messaging.plain(event, message)
                return

            # /jmfav <folder_id> [页码] — 查看指定文件夹内容（0 按客户端语义标注）
            if len(args) >= 2 and args[1].isdigit():
                if len(args) > 3:
                    yield self.messaging.plain(event, "用法：/jmfav <文件夹id> [页码]")
                    return
                folder_id = args[1]
                page = 1
                if len(args) == 3:
                    if not args[2].isdigit() or int(args[2]) <= 0:
                        yield self.messaging.plain(event, "❌ 页码必须是大于 0 的整数")
                        return
                    page = int(args[2])
                title = f"⭐ 收藏夹 [ID:{folder_id}]"
                note = ""
                if folder_id == "0":
                    title = f"⭐ {self._zero_folder_label()}"
                    note = self._zero_folder_note()
                yield self.messaging.plain(event, f"⭐ 获取收藏夹 [ID:{folder_id}] 的内容...")
                reply = await self.favorites.render_favorites(
                    client, folder_id, title, 20, page=page
                )
                if note:
                    reply += "\n\n" + note
                yield self.messaging.plain(event, reply)
                return

            # /jmfav — 按来源分组列出全部收藏（ID:0 + 各文件夹）
            yield self.messaging.plain(event, "⭐ 获取我的收藏夹列表...")
            yield self.messaging.plain(event, await self._render_groups(client))

        except Exception as e:
            yield self.messaging.plain(event, self.client.handle_exception(e, "收藏夹操作"))

    def _zero_folder_label(self):
        """ID:0 的客户端语义：HTML=未分组，API=全部。"""
        if str(getattr(self.settings, "client_type", "api")).lower() == "api":
            return "全部收藏 [ID:0]"
        return "未分组收藏 [ID:0]"

    def _zero_folder_note(self):
        if str(getattr(self.settings, "client_type", "api")).lower() == "api":
            return (
                "💡 API 下 [ID:0] 是「全部收藏」，文件夹内容是其子集，"
                "分组列表会有重叠；未分组无法单独筛选。"
            )
        return "💡 HTML 下 [ID:0] 是「未分组（默认夹）」，与文件夹内容不重叠。"

    async def _folder_list_items(self, client):
        """读取并去重收藏夹列表；过滤 fid=0 占位项。"""
        page = await self.favorites.fetch_folder(client, 1, "0")
        folders = []
        seen = set()
        for fid, fname in page.iter_folder_id_name():
            fid = str(fid)
            if fid == "0" or fid in seen:
                continue
            seen.add(fid)
            folders.append((fid, fname))
        return folders

    async def _folder_name(self, client, folder_id):
        """按 FID 取夹名；取不到返回空串。"""
        folder_id = str(folder_id)
        try:
            for fid, fname in await self._folder_list_items(client):
                if fid == folder_id:
                    return self.text.safe_text(
                        fname, self.settings.convert_title
                    )
        except Exception as e:
            logger.warning(f"读取收藏夹名称失败: {e}")
        return ""

    async def _rename_conflict(self, client, folder_id, name):
        """本地校验改名：找不到、名称未变化、与其他夹同名。

        返回提示文案；空串表示可以继续。
        """
        folders = await self._folder_list_items(client)
        folder_id = str(folder_id)
        old_name = next(
            (fname for fid, fname in folders if fid == folder_id), None
        )
        if old_name is None:
            return f"❌ 找不到收藏夹 [ID:{folder_id}]，请先 /jmfav 确认 FID"
        if str(name).strip() == str(old_name).strip():
            return f"ℹ️ 收藏夹 [ID:{folder_id}] 名称未变化"
        duplicate = next(
            (
                fid
                for fid, fname in folders
                if fid != folder_id
                and str(fname).strip() == str(name).strip()
            ),
            None,
        )
        if duplicate:
            return (
                f"❌ 已存在同名收藏夹 [ID:{duplicate}]「{name.strip()}」，"
                "请换一个名称（同名夹会让后续移动难以区分）"
            )
        return ""

    async def _render_groups(self, client):
        """按来源分组展示全部收藏：ID:0 分组 + 每个自定义文件夹。"""
        folders = await self._folder_list_items(client)

        blocks = [
            await self.favorites.group_summary(
                client, "0", self._zero_folder_label(), 5
            )
        ]
        for fid, fname in folders[:8]:
            name = self.text.safe_text(fname, self.settings.convert_title)
            blocks.append(
                await self.favorites.group_summary(
                    client, fid, f"[ID:{fid}] {name}", 3
                )
            )
        if len(folders) > 8:
            blocks.append(
                f"  …还有 {len(folders) - 8} 个文件夹，"
                "/jmfav list 查看全部"
            )

        reply = "⭐ 我的收藏夹（按来源分组）\n\n" + "\n\n".join(blocks)
        reply += "\n\n" + self._zero_folder_note()
        reply += "\n💡 /jmfav <文件夹id> [页码] 查看完整列表（每页 20 本）"
        return reply

    async def _render_folder_list_page(self, client, page=1, per_page=10):
        """分页渲染文件夹列表（只列名称，不拉每个夹的内容）。"""
        page = max(1, int(page or 1))
        folders = await self._folder_list_items(client)
        if not folders:
            return "⭐ 暂无自定义收藏夹；用 /jmfav mk <名称> 新建"
        total_pages = max(1, math.ceil(len(folders) / per_page))
        if page > total_pages:
            return (
                f"⭐ 收藏夹列表：第{page}页没有更多了"
                f"（共{len(folders)}个，最多{total_pages}页）"
            )
        start = (page - 1) * per_page
        chunk = folders[start:start + per_page]
        lines = []
        for fid, fname in chunk:
            fname_cn = self.text.safe_text(fname, self.settings.convert_title)
            lines.append(f"  📁 [ID:{fid}] {fname_cn}")
        reply = (
            f"⭐ 我的收藏夹文件夹（共{len(folders)}个，"
            f"第{page}/{total_pages}页）：\n\n" + "\n".join(lines)
        )
        if page < total_pages:
            reply += f"\n\n下一页：/jmfav list {page + 1}"
        reply += "\n\n💡 /jmfav <文件夹id> [页码] 查看内容"
        return reply

    async def _render_folders(self, client):
        """渲染收藏夹文件夹列表；没有文件夹时回退显示「全部」收藏。"""
        folders = await self._folder_list_items(client)
        if not folders:
            return await self.favorites.render_favorites(
                client, '0', "⭐ 我的收藏", 20
            )
        folder_lines = []
        for fid, fname in folders:
            fname_cn = self.text.safe_text(fname, self.settings.convert_title)
            folder_lines.append(f"  📁 [ID:{fid}] {fname_cn}")
        zero_hint = (
            "查看全部收藏"
            if str(getattr(self.settings, "client_type", "api")).lower() == "api"
            else "查看未分组"
        )
        reply = "⭐ 我的收藏夹文件夹：\n\n" + "\n".join(folder_lines)
        reply += (
            f"\n\n💡 /jmfav <文件夹id> 查看内容，/jmfav 0 {zero_hint}"
            "\n   /jmfav list [页码] 查看全部文件夹"
            "\n   /jmfav mk <名称> 新建，/jmfav rename <id> <新名称> 重命名"
            "\n   /jmfav rm <id> 删除空收藏夹，/jmfav mv <漫画id> <文件夹id> 移动"
        )
        return reply
