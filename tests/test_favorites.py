import asyncio
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent))

from astrbot_plugin_jmcomic.services.favorites import FavoritesService  # noqa: E402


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


if __name__ == "__main__":
    unittest.main()
