import asyncio
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent))

from astrbot_plugin_jmcomic.handlers.favorites import FavoritesHandler  # noqa: E402
from astrbot_plugin_jmcomic.services.favorites import FavoritesService  # noqa: E402


class FakeClient:
    """收藏写接口的转发记录。"""

    def __init__(self, fail_first=False):
        self.calls = []
        self.fail_first = fail_first

    def create_favorite_folder(self, name, username=""):
        self.calls.append(("create", name, username))
        return "ok"

    def rename_favorite_folder(self, folder_id, name, username=""):
        self.calls.append(("rename", folder_id, name, username))
        return "ok"

    def delete_favorite_folder(self, folder_id, username=""):
        self.calls.append(("delete", folder_id, username))
        return "ok"

    def move_favorite_album(self, album_id, folder_id, username=""):
        self.calls.append(("move", album_id, folder_id, username))
        if self.fail_first:
            self.fail_first = False
            raise RuntimeError("401 未登录")
        return "ok"


class FakeManager:
    def __init__(self):
        self.refreshes = 0

    def configured_username(self):
        return "user"

    def is_auth_error(self, error):
        return "401" in str(error)

    def refresh_client(self):
        self.refreshes += 1
        return FakeClient()

    def failover_domain(self):
        return False


def make_service(client_type="api", manager=None):
    settings = SimpleNamespace(
        convert_title=False,
        convert_tags=False,
        client_type=client_type,
    )
    return FavoritesService(
        settings, manager or FakeManager(), _FakeText(), None, None
    )


class _FakeText:
    def safe_text(self, value, _convert=False):
        return value


class _Page:
    def __init__(self, total=0, items=None, folders=None):
        self.total = total
        self.items = list(items or [])
        self.folders = list(folders or [])

    def iter_id_title_tag(self):
        return iter(self.items)

    def iter_folder_id_name(self):
        return iter(self.folders)


class FavoriteFolderWriteTest(unittest.TestCase):
    def test_create_rename_delete_move_forward_username(self):
        service = make_service()
        client = FakeClient()

        async def run():
            await service.create_folder(client, "分类A")
            await service.rename_folder(client, "12", "分类B")
            await service.delete_folder(client, "12")
            await service.move_album_to_folder(client, "345", "12")

        asyncio.run(run())

        self.assertEqual(
            client.calls,
            [
                ("create", "分类A", "user"),
                ("rename", "12", "分类B", "user"),
                ("delete", "12", "user"),
                ("move", "345", "12", "user"),
            ],
        )

    def test_auth_error_refreshes_and_retries_once(self):
        manager = FakeManager()
        service = make_service(manager=manager)
        client = FakeClient(fail_first=True)

        asyncio.run(service.move_album_to_folder(client, "345", "12"))

        self.assertEqual(manager.refreshes, 1)


class _GenClient:
    """模拟 API：folder_id=0 是全部，其他 FID 是各夹内容。"""

    def __init__(self):
        self.data = {
            "0": [(str(i), f"书{i}", ["tag"]) for i in range(1, 26)],
            "100": [("1", "书1", []), ("2", "书2", []), ("2", "书2", [])],
            "200": [("3", "书3", [])],
        }

    def favorite_folder(self, page, folder_id="0", username=""):
        return _Page(
            total=len(self.data["0"]),
            items=[],
            folders=[
                ("0", "請選擇資料夾"),
                ("100", "甲"),
                ("200", "乙"),
                ("100", "甲"),
            ],
        )

    def favorite_folder_gen(self, folder_id="0", username=""):
        yield _Page(len(self.data.get(folder_id, [])), self.data.get(folder_id, []))


class ApiUngroupedTest(unittest.TestCase):
    def test_ungrouped_is_all_minus_folders(self):
        service = make_service("api")
        client = _GenClient()

        items = asyncio.run(service.ungrouped_items(client))
        ids = [aid for aid, _title, _tags in items]

        # 1/2/3 在 100/200 里，被减掉；其余 4..25 保留
        self.assertEqual(ids, [str(i) for i in range(4, 26)])

    def test_ungrouped_cache_and_invalidation(self):
        service = make_service("api")
        client = _GenClient()

        first = asyncio.run(service.ungrouped_items(client))
        client.data["0"].append(("26", "新书", []))
        cached = asyncio.run(service.ungrouped_items(client))
        self.assertEqual(len(cached), len(first))

        service.clear_client_cache(client)
        refreshed = asyncio.run(service.ungrouped_items(client))
        self.assertEqual(len(refreshed), len(first) + 1)


class _HtmlUngroupedClient:
    def __init__(self):
        self.pages = {
            1: [(str(i), f"书{i}", []) for i in range(1, 21)],
            2: [(str(i), f"书{i}", []) for i in range(21, 36)],
        }

    def favorite_folder(self, page, folder_id="0", username=""):
        # HTML 的 total 是全部收藏数，不是未分组数
        return _Page(21, self.pages.get(page, []))


class HtmlUngroupedRenderTest(unittest.TestCase):
    def test_no_total_and_heuristic_next(self):
        service = make_service("html")
        client = _HtmlUngroupedClient()

        first = asyncio.run(
            service.render_favorites(
                client, "0", "⭐ 未分组收藏 [ID:0]", 20, page=1
            )
        )
        self.assertIn("本页 20 本", first)
        self.assertNotIn("共21本", first)
        self.assertIn("下一页：/jmfav list 0 2", first)

        second = asyncio.run(
            service.render_favorites(
                client, "0", "⭐ 未分组收藏 [ID:0]", 20, page=2
            )
        )
        self.assertIn("本页 15 本", second)
        self.assertNotIn("下一页", second)

    def test_page_beyond_all_favorites_upper_bound(self):
        service = make_service("html")

        text = asyncio.run(
            service.render_favorites(
                _HtmlUngroupedClient(), "0", "⭐ 未分组收藏 [ID:0]", 20, page=3
            )
        )

        self.assertIn("第3页没有更多了", text)

    def test_clamped_first_page_is_treated_as_end(self):
        class ClampClient:
            def favorite_folder(self, page, folder_id="0", username=""):
                return _Page(21, [(str(i), f"书{i}", []) for i in range(1, 21)])

        text = asyncio.run(
            make_service("html").render_favorites(
                ClampClient(), "0", "⭐ 未分组收藏 [ID:0]", 20, page=2
            )
        )

        self.assertIn("第2页没有更多了", text)
        self.assertNotIn("[JM1]", text)


class _FolderPageClient:
    def __init__(self, total=25):
        self.items = [
            (str(i), f"书{i}", []) for i in range(1, total + 1)
        ]

    def favorite_folder(self, page, folder_id="0", username=""):
        start = (page - 1) * 20
        return _Page(len(self.items), self.items[start:start + 20])


class FolderPaginationTest(unittest.TestCase):
    def test_page_one_has_next(self):
        text = asyncio.run(
            make_service("api").render_favorites(
                _FolderPageClient(), "123", "⭐ 收藏夹 [ID:123] 甲", 20, page=1
            )
        )
        self.assertIn("共25本，第1/2页", text)
        self.assertIn("1. [JM1]", text)
        self.assertIn("20. [JM20]", text)
        self.assertIn("下一页：/jmfav list 123 2", text)

    def test_page_two_global_index(self):
        text = asyncio.run(
            make_service("api").render_favorites(
                _FolderPageClient(), "123", "⭐ 收藏夹 [ID:123] 甲", 20, page=2
            )
        )
        self.assertIn("第2/2页", text)
        self.assertIn("21. [JM21]", text)
        self.assertIn("25. [JM25]", text)
        self.assertNotIn("下一页", text)

    def test_out_of_range(self):
        text = asyncio.run(
            make_service("api").render_favorites(
                _FolderPageClient(), "123", "⭐ 收藏夹 [ID:123] 甲", 20, page=3
            )
        )
        self.assertIn("第3页没有更多了", text)


class _Access:
    def check_permission(self, event):
        return True

    def is_owner(self, event):
        return True

    def permission_denied_text(self, event):
        return "no"

    def owner_required_text(self):
        return "no"


class _Messaging:
    def plain(self, event, text):
        return text


class _Event:
    def __init__(self, text):
        self.message_str = text
        self.unified_msg_origin = "umo"

    def get_sender_id(self):
        return "u"


class _Selection:
    def normalize_target(self, raw):
        return "", raw


class _HandlerFavorites:
    PAGE_SIZE = 20

    def __init__(self, folders=None):
        self.folders = folders or [("0", "請選擇資料夾"), ("100", "甲")]
        self.calls = []
        self.moves = []
        self.added = []
        self.is_fav = True

    async def fetch_folder(self, client, page=1, folder_id="0"):
        return _Page(0, [], self.folders)

    async def render_favorites(
        self, client, folder_id="0", title="", limit=20, page=1
    ):
        self.calls.append((folder_id, page, title))
        return "CONTENT"

    async def favorite_state(self, client, album_id):
        return self.is_fav, None

    async def add_favorite(self, client, album_id, folder_id="0"):
        self.added.append((album_id, folder_id))

    def clear_client_cache(self, client):
        pass

    async def move_album_to_folder(self, client, album_id, folder_id):
        self.moves.append((album_id, folder_id))


class _ClientManager:
    async def get_client_async(self):
        return SimpleNamespace(move_favorite_album=lambda *a, **k: None)

    def configured_username(self):
        return "user"

    def handle_exception(self, error, action="操作"):
        return f"ERR:{error}"


def make_handler(favorites=None, client_type="api"):
    return FavoritesHandler(
        SimpleNamespace(
            convert_title=False,
            client_type=client_type,
            confirm_timeout=30,
        ),
        _Access(),
        _ClientManager(),
        _Selection(),
        favorites or _HandlerFavorites(),
        _FakeText(),
        SimpleNamespace(pending_exports={}, pending_folder_ops={}),
        _Messaging(),
    )


async def _collect(handler, command):
    return [text async for text in handler.handle(_Event(command))]


class HandlerDispatchTest(unittest.TestCase):
    def test_list_reaches_page_branch(self):
        favorites = _HandlerFavorites()
        messages = asyncio.run(_collect(make_handler(favorites), "/jmfav list 100 2"))

        self.assertEqual(messages[-1], "CONTENT")
        self.assertEqual(favorites.calls[0][0], "100")
        self.assertEqual(favorites.calls[0][1], 2)
        self.assertIn("[ID:100] 甲", favorites.calls[0][2])

    def test_list_zero_is_ungrouped(self):
        favorites = _HandlerFavorites()
        asyncio.run(_collect(make_handler(favorites), "/jmfav list 0 1"))

        self.assertEqual(favorites.calls[0][0], "0")
        self.assertIn("未分组收藏 [ID:0]", favorites.calls[0][2])

    def test_list_unknown_fid(self):
        favorites = _HandlerFavorites()
        messages = asyncio.run(_collect(make_handler(favorites), "/jmfav list 999"))

        self.assertIn("找不到收藏夹 [ID:999]", messages[-1])
        self.assertEqual(favorites.calls, [])

    def test_legacy_fid_gets_hint(self):
        messages = asyncio.run(_collect(make_handler(), "/jmfav 0"))

        self.assertIn("请用 /jmfav list", messages[-1])

    def test_list_requires_fid(self):
        messages = asyncio.run(_collect(make_handler(), "/jmfav list"))

        self.assertIn("用法：/jmfav list", messages[-1])

    def test_list_rejects_bad_page(self):
        messages = asyncio.run(_collect(make_handler(), "/jmfav list 100 0"))

        self.assertIn("页码必须", messages[-1])

    def test_no_args_lists_folders(self):
        messages = asyncio.run(_collect(make_handler(), "/jmfav"))

        self.assertIn("[ID:100] 甲", messages[-1])
        self.assertIn("/jmfav list <文件夹id>", messages[-1])

    def test_mv_unknown_folder_rejected_locally(self):
        favorites = _HandlerFavorites()
        messages = asyncio.run(
            _collect(make_handler(favorites), "/jmfav mv 1433948 999")
        )

        self.assertIn("找不到收藏夹 [ID:999]", messages[-1])
        self.assertEqual(favorites.moves, [])

    def test_add_tail_uses_ungrouped_title(self):
        favorites = _HandlerFavorites()
        favorites.is_fav = False
        messages = asyncio.run(
            _collect(make_handler(favorites), "/jmfav add 123")
        )

        self.assertIn("✅ 已收藏 JM123", messages[-1])
        self.assertEqual(favorites.calls[-1][0], "0")
        self.assertIn("未分组收藏 [ID:0]", favorites.calls[-1][2])


class _ConflictFavorites(_HandlerFavorites):
    def __init__(self):
        super().__init__(
            [("0", "請選擇資料夾"), ("100", "旧名"), ("200", "已有")]
        )


class FavoriteRenameConflictTest(unittest.TestCase):
    def _handler(self):
        return make_handler(_ConflictFavorites())

    def test_same_name(self):
        text = asyncio.run(
            self._handler()._rename_conflict(object(), "100", "旧名")
        )
        self.assertIn("名称未变化", text)

    def test_duplicate_name(self):
        text = asyncio.run(
            self._handler()._rename_conflict(object(), "100", "已有")
        )
        self.assertIn("已存在同名收藏夹 [ID:200]", text)

    def test_unknown_folder(self):
        text = asyncio.run(
            self._handler()._rename_conflict(object(), "999", "新名")
        )
        self.assertIn("找不到收藏夹", text)

    def test_valid_name(self):
        text = asyncio.run(
            self._handler()._rename_conflict(object(), "100", "新名")
        )
        self.assertEqual(text, "")


if __name__ == "__main__":
    unittest.main()
