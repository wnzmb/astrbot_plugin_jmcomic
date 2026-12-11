import asyncio
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent))

from astrbot_plugin_jmcomic.handlers.system import (  # noqa: E402
    _html_domain_fallback,
    _login_state_line,
)


class _DailyClient:
    def __init__(self, uid=None, fail=False):
        self._user_id = uid
        self.fail = fail
        self.daily_calls = 0

    def get_daily(self):
        self.daily_calls += 1
        if self.fail:
            raise RuntimeError("boom")
        return SimpleNamespace()


class HtmlDomainFallbackTest(unittest.TestCase):
    def test_prefers_domain_html_list(self):
        module_config = SimpleNamespace(
            DOMAIN_HTML_LIST=["a.example", "b.example"],
            DOMAIN_HTML="legacy.example",
        )

        self.assertEqual(
            _html_domain_fallback(module_config),
            ["a.example", "b.example"],
        )

    def test_reads_legacy_string_before_2_7_12(self):
        module_config = SimpleNamespace(
            DOMAIN_HTML_LIST=None,
            DOMAIN_HTML="legacy.example",
        )

        self.assertEqual(_html_domain_fallback(module_config), ["legacy.example"])

    def test_2_7_12_without_domain_html_returns_empty(self):
        """2.7.12 移除了 DOMAIN_HTML，缺失时不能抛 AttributeError。"""
        module_config = SimpleNamespace(DOMAIN_HTML_LIST=None)

        self.assertEqual(_html_domain_fallback(module_config), [])

    def test_none_module_config(self):
        self.assertEqual(_html_domain_fallback(None), [])


class LoginStateLineTest(unittest.TestCase):
    def test_bug_037_html_client_without_uid_uses_daily(self):
        """BUG-037：HTML 客户端不写 _user_id，取到签到数据即视为已登录。"""
        client = _DailyClient(uid=None)

        line = asyncio.run(_login_state_line(client))

        self.assertIn("✅", line)
        self.assertIn("HTML", line)
        self.assertEqual(client.daily_calls, 1)

    def test_bug_037_html_client_daily_failure_keeps_warning(self):
        client = _DailyClient(uid=None, fail=True)

        line = asyncio.run(_login_state_line(client))

        self.assertIn("⚠️", line)
        self.assertIn("未获取到 uid", line)

    def test_uid_present_reports_normal(self):
        client = _DailyClient(uid="100")

        line = asyncio.run(_login_state_line(client))

        self.assertIn("✅ 正常", line)
        self.assertEqual(client.daily_calls, 1)


if __name__ == "__main__":
    unittest.main()
