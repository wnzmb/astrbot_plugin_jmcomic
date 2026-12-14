import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent))

from astrbot_plugin_jmcomic.services.access import AccessService  # noqa: E402


class FakeEvent:
    def __init__(self, group_id=None, sender_id="u1", admin=False, role=None):
        self.group_id = group_id
        self.sender_id = sender_id
        self.admin = admin
        self.role = role

    def get_group_id(self):
        return self.group_id

    def get_sender_id(self):
        return self.sender_id

    def is_admin(self):
        return self.admin


def make_service(**overrides):
    settings = SimpleNamespace(
        allow_group=True,
        enabled_groups=set(),
        owner_ids=set(),
    )
    for key, value in overrides.items():
        setattr(settings, key, value)
    return AccessService(settings)


class AccessTest(unittest.TestCase):
    def test_private_chat_always_allowed(self):
        service = make_service(allow_group=False, enabled_groups={"999"})

        self.assertTrue(service.check_permission(FakeEvent(group_id=None)))

    def test_group_disabled(self):
        service = make_service(allow_group=False)
        event = FakeEvent(group_id="123")

        self.assertFalse(service.check_permission(event))
        self.assertIn("关闭群聊", service.permission_denied_text(event))

    def test_group_whitelist(self):
        service = make_service(enabled_groups={"123"})

        self.assertTrue(service.check_permission(FakeEvent(group_id="123")))
        denied = FakeEvent(group_id="456")
        self.assertFalse(service.check_permission(denied))
        self.assertIn("群白名单", service.permission_denied_text(denied))

    def test_empty_whitelist_allows_all_groups(self):
        service = make_service(enabled_groups=set())

        self.assertTrue(service.check_permission(FakeEvent(group_id="456")))

    def test_admin_uses_event_method_or_role(self):
        service = make_service()

        self.assertTrue(service.is_admin(FakeEvent(admin=True)))
        self.assertFalse(service.is_admin(FakeEvent(admin=False)))

        class LegacyEvent:
            role = "admin"

        self.assertTrue(service.is_admin(LegacyEvent()))

    def test_owner_requires_configured_id(self):
        service = make_service(owner_ids={"u1"})

        self.assertTrue(service.is_owner(FakeEvent(sender_id="u1")))
        self.assertFalse(service.is_owner(FakeEvent(sender_id="u2")))
        self.assertIn("仅限 JM 账号号主", service.owner_required_text())

    def test_owner_unconfigured_message_mentions_setup(self):
        service = make_service(owner_ids=set())

        self.assertFalse(service.is_owner(FakeEvent(sender_id="u1")))
        self.assertIn("owner_ids", service.owner_required_text())


if __name__ == "__main__":
    unittest.main()
