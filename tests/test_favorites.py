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
    async def fetch_folder(self, client, page=1):
        return _FolderPage(
            [("0", "請選擇資料夾"), ("4851501", "测试夹")]
        )

    async def render_favorites(self, *args, **kwargs):
        return "fallback"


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


if __name__ == "__main__":
    unittest.main()
