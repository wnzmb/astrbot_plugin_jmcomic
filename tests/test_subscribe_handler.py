import asyncio
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent))

from astrbot_plugin_jmcomic.handlers.subscribe import SubscribeHandler  # noqa: E402


class FakeAccess:
    @staticmethod
    def check_permission(event):
        return True


class FakeSubscriptions:
    def __init__(self):
        self.saved = []
        self.snapshot_calls = 0

    @staticmethod
    def load():
        return {}

    def save(self, data):
        self.saved.append(data)

    def snapshot(self, album):
        self.snapshot_calls += 1
        return {"photo_ids": ["1", "2"], "title": "测试漫画"}


class FakeClient:
    @staticmethod
    def get_client():
        return FakeClient()

    @staticmethod
    def get_album_detail(album_id, allow_redirect=True):
        return SimpleNamespace(name="测试漫画")

    @staticmethod
    def handle_exception(error, action=""):
        return f"ERR:{error}"


class FakeCatalog:
    @staticmethod
    def looks_like_chapter_album(album):
        return False


class FakeSelection:
    @staticmethod
    def normalize_target(raw):
        return "", raw


class FakeText:
    @staticmethod
    def safe_text(value, _convert=False):
        return value


class FakeMessaging:
    @staticmethod
    def plain(event, text):
        return text


class FakeEvent:
    def __init__(self, text):
        self.message_str = text
        self.unified_msg_origin = "umo"


def make_handler(subscriptions=None):
    return SubscribeHandler(
        SimpleNamespace(convert_title=False, subscribe_interval=3600),
        FakeAccess(),
        FakeClient(),
        FakeCatalog(),
        FakeSelection(),
        subscriptions or FakeSubscriptions(),
        FakeText(),
        FakeMessaging(),
    )


async def _collect(handler, command):
    return [text async for text in handler.handle(FakeEvent(command))]


class SubscribeCommandTest(unittest.TestCase):
    def test_no_args_shows_usage(self):
        subscriptions = FakeSubscriptions()
        messages = asyncio.run(_collect(make_handler(subscriptions), "/jmsub"))

        self.assertIn("用法：", messages[-1])
        self.assertIn("/jmsub <漫画id>", messages[-1])
        self.assertEqual(subscriptions.snapshot_calls, 0)

    def test_add_is_not_a_valid_alias(self):
        subscriptions = FakeSubscriptions()
        messages = asyncio.run(
            _collect(make_handler(subscriptions), "/jmsub add 43164")
        )

        self.assertIn("用法：", messages[-1])
        self.assertEqual(subscriptions.snapshot_calls, 0)

    def test_plain_id_subscribes(self):
        subscriptions = FakeSubscriptions()
        messages = asyncio.run(
            _collect(make_handler(subscriptions), "/jmsub 43164")
        )

        self.assertEqual(subscriptions.snapshot_calls, 1)
        self.assertIn("已订阅", messages[-1])
        self.assertTrue(subscriptions.saved)

    def test_delete_requires_id(self):
        subscriptions = FakeSubscriptions()
        messages = asyncio.run(
            _collect(make_handler(subscriptions), "/jmsub del")
        )

        self.assertIn("用法：/jmsub del", messages[-1])
        self.assertEqual(subscriptions.snapshot_calls, 0)


if __name__ == "__main__":
    unittest.main()
