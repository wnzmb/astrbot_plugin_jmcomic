import asyncio
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent))

from astrbot_plugin_jmcomic.services.favorites import FavoritesService  # noqa: E402
from astrbot_plugin_jmcomic.handlers.favorites import FavoritesHandler  # noqa: E402


class FakeClient:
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


def make_service(manager=None):
    return FavoritesService(
        SimpleNamespace(), manager or FakeManager(), None, None, None
    )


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
        service = make_service(manager)
        client = FakeClient(fail_first=True)

        asyncio.run(service.move_album_to_folder(client, "345", "12"))

        self.assertEqual(manager.refreshes, 1)


class _FolderPage:
    def __init__(self, folders):
        self.folders = folders

    def iter_folder_id_name(self):
        return iter(self.folders)


class _FakeFavorites:
    async def fetch_folder(self, client, page=1, folder_id="0"):
        return _FolderPage(
            [("0", "請選擇資料夾"), ("4851501", "测试夹")]
        )

    async def render_favorites(self, *args, **kwargs):
        return "fallback"

    async def group_summary(self, *args, **kwargs):
        return "summary"


class _FakeText:
    def safe_text(self, value, _convert=False):
        return value


class FavoriteFolderListTest(unittest.TestCase):
    def test_hint_exposes_all_folder_entry(self):
        handler = FavoritesHandler(
            SimpleNamespace(convert_title=False),
            None,
            None,
            None,
            _FakeFavorites(),
            _FakeText(),
            None,
            None,
        )

        text = asyncio.run(handler._render_folders(object()))

        self.assertIn("[ID:4851501]", text)
        # fid=0 是「全部/請選擇資料夾」，不作为真实文件夹展示
        self.assertNotIn("[ID:0]", text)
        self.assertIn("/jmfav 0 查看全部收藏", text)


class _SummaryPage:
    def __init__(self, total, items):
        self.total = total
        self.items = items

    def iter_id_title_tag(self):
        return iter(self.items)


class _SummaryClient:
    def favorite_folder(self, page, folder_id="0", username=""):
        return _SummaryPage(
            10,
            [
                (str(i), f"标题{i}", ["tag"])
                for i in range(1, 8)
            ],
        )


class _SummaryManager:
    def configured_username(self):
        return "user"

    def is_auth_error(self, error):
        return False


class FavoriteGroupSummaryTest(unittest.TestCase):
    def test_limit_and_remaining_hint(self):
        service = FavoritesService(
            SimpleNamespace(convert_title=False, convert_tags=False),
            _SummaryManager(),
            _FakeText(),
            None,
            None,
        )

        text = asyncio.run(
            service.group_summary(_SummaryClient(), "0", "全部收藏 [ID:0]", 5)
        )

        self.assertIn("共10本", text)
        self.assertIn("1. [JM1] 标题1", text)
        self.assertIn("5. [JM5] 标题5", text)
        self.assertNotIn("6. [JM6]", text)
        self.assertIn("…还有 5 本，/jmfav 0 查看", text)

    def test_empty_group(self):
        class EmptyClient:
            def favorite_folder(self, page, folder_id="0", username=""):
                return _SummaryPage(0, [])

        service = FavoritesService(
            SimpleNamespace(convert_title=False, convert_tags=False),
            _SummaryManager(),
            _FakeText(),
            None,
            None,
        )

        text = asyncio.run(service.group_summary(EmptyClient(), "0", "空夹"))

        self.assertIn("共0本", text)
        self.assertIn("空", text)


class _GroupPage:
    def __init__(self, folders):
        self.folders = folders

    def iter_folder_id_name(self):
        return iter(self.folders)


class _GroupFakeFavorites:
    async def fetch_folder(self, client, page=1, folder_id="0"):
        return _GroupPage(
            [
                ("0", "請選擇資料夾"),
                ("4851501", "测试夹"),
                ("4851501", "测试夹"),
            ]
        )

    async def group_summary(self, client, folder_id, title, limit=5):
        return f"{title}|limit={limit}"


class FavoriteGroupRenderTest(unittest.TestCase):
    def _render(self, client_type):
        handler = FavoritesHandler(
            SimpleNamespace(convert_title=False, client_type=client_type),
            None,
            None,
            None,
            _GroupFakeFavorites(),
            _FakeText(),
            None,
            None,
        )
        return asyncio.run(handler._render_groups(object()))

    def test_html_labels_zero_as_ungrouped(self):
        text = self._render("html")

        self.assertIn("未分组收藏 [ID:0]", text)
        self.assertIn("HTML 下 [ID:0] 是「未分组", text)
        self.assertIn("[ID:4851501] 测试夹|limit=3", text)
        # 重复文件夹只出现一次
        self.assertEqual(text.count("4851501"), 1)

    def test_api_labels_zero_as_all(self):
        text = self._render("api")

        self.assertIn("全部收藏 [ID:0]", text)
        self.assertIn("API 下 [ID:0] 是「全部收藏」", text)


class _PagedClient:
    def __init__(self, total=25):
        self.items = [
            (str(i), f"书名{i}", ["tag"]) for i in range(1, total + 1)
        ]

    def favorite_folder(self, page, folder_id="0", username=""):
        start = (page - 1) * 20
        return _SummaryPage(len(self.items), self.items[start:start + 20])


class FavoritePaginationTest(unittest.TestCase):
    def _service(self):
        return FavoritesService(
            SimpleNamespace(convert_title=False, convert_tags=False),
            _SummaryManager(),
            _FakeText(),
            None,
            None,
        )

    def test_page_one_shows_next_hint(self):
        text = asyncio.run(
            self._service().render_favorites(
                _PagedClient(), "0", "⭐ 全部收藏", 20, page=1
            )
        )

        self.assertIn("第1/2页", text)
        self.assertIn("1. [JM1]", text)
        self.assertIn("20. [JM20]", text)
        self.assertIn("下一页：/jmfav 0 2", text)

    def test_page_two_uses_global_index(self):
        text = asyncio.run(
            self._service().render_favorites(
                _PagedClient(), "0", "⭐ 全部收藏", 20, page=2
            )
        )

        self.assertIn("第2/2页", text)
        self.assertIn("21. [JM21]", text)
        self.assertIn("25. [JM25]", text)
        self.assertNotIn("下一页", text)

    def test_page_out_of_range(self):
        text = asyncio.run(
            self._service().render_favorites(
                _PagedClient(), "0", "⭐ 全部收藏", 20, page=3
            )
        )

        self.assertIn("第3页没有更多了", text)
        self.assertIn("共25本", text)


class _ManyFolderFavorites:
    def __init__(self, count):
        self.folders = [("0", "請選擇資料夾")] + [
            (str(1000 + i), f"夹{i}") for i in range(count)
        ]

    async def fetch_folder(self, client, page=1, folder_id="0"):
        return _GroupPage(self.folders)


class FavoriteFolderListPaginationTest(unittest.TestCase):
    def _render(self, count, page):
        handler = FavoritesHandler(
            SimpleNamespace(convert_title=False, client_type="api"),
            None,
            None,
            None,
            _ManyFolderFavorites(count),
            _FakeText(),
            None,
            None,
        )
        return asyncio.run(handler._render_folder_list_page(object(), page))

    def test_first_page_and_next_hint(self):
        text = self._render(12, 1)

        self.assertIn("共12个，第1/2页", text)
        self.assertIn("[ID:1009] 夹9", text)
        self.assertNotIn("[ID:1010] 夹10", text)
        self.assertIn("下一页：/jmfav list 2", text)

    def test_last_page(self):
        text = self._render(12, 2)

        self.assertIn("第2/2页", text)
        self.assertIn("[ID:1011] 夹11", text)
        self.assertNotIn("下一页", text)

    def test_out_of_range(self):
        text = self._render(12, 3)

        self.assertIn("第3页没有更多了", text)


class _ConflictFavorites(_ManyFolderFavorites):
    def __init__(self):
        super().__init__(0)
        self.folders = [
            ("0", "請選擇資料夾"),
            ("100", "旧名"),
            ("200", "已有"),
        ]


class FavoriteRenameConflictTest(unittest.TestCase):
    def _handler(self):
        return FavoritesHandler(
            SimpleNamespace(convert_title=False, client_type="api"),
            None,
            None,
            None,
            _ConflictFavorites(),
            _FakeText(),
            None,
            None,
        )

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
