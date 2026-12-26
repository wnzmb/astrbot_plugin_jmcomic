import asyncio
import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent))

from astrbot_plugin_jmcomic.core.client import JmClientManager  # noqa: E402


class FakeClient:
    def __init__(self, domains=None):
        self.domains = list(domains or [])
        self.set_calls = []

    def get_domain_list(self):
        return list(self.domains)

    def set_domain_list(self, domains):
        self.set_calls.append(list(domains))
        self.domains = list(domains)


class FakeOption:
    def __init__(self, domains):
        self.client = SimpleNamespace(domain={"api": list(domains)})

    def new_jm_client(self):
        return FakeClient()


def make_manager(domains, custom=None, busy=None):
    settings = SimpleNamespace(
        client_type="api",
        option=FakeOption(domains),
        login_ttl_minutes=10,
        username="",
        password="",
        custom_domains=list(custom or []),
        use_proxy=False,
        proxy_url="",
        domain_auto_refresh=False,
        domain_refresh_interval=21600,
    )
    return JmClientManager(settings, is_busy=busy)


class DomainRefreshTest(unittest.TestCase):
    def test_custom_domain_skips_refresh(self):
        manager = make_manager(["custom.example"], custom=["custom.example"])
        calls = []
        manager._fetch_upstream_domains = lambda: calls.append(1) or []

        self.assertFalse(
            manager.refresh_domains_from_upstream("manual", force=True)
        )
        self.assertEqual(calls, [])
        self.assertIn("跳过", manager.domain_refresh_status())

    def test_refresh_merges_new_domains_and_keeps_old(self):
        manager = make_manager(["old.example"])
        manager._fetch_upstream_domains = lambda: [
            "new.example",
            "old.example",
        ]
        manager._probe_domain = lambda domain: domain == "new.example"
        cached = FakeClient(["login.example"])
        manager._cached_client = cached

        self.assertTrue(
            manager.refresh_domains_from_upstream(
                "failover", force=True, defer_if_busy=False
            )
        )
        self.assertEqual(
            manager.settings.option.client.domain["api"],
            ["new.example", "old.example"],
        )
        self.assertIsNone(manager._cached_client)
        # 不调用在线客户端的 set_domain_list，登录域名固定逻辑不受影响
        self.assertEqual(cached.set_calls, [])
        status = manager.domain_refresh_status()
        self.assertIn("候选耗尽", status)
        self.assertIn("可用 1 个", status)

    def test_refresh_keeps_old_list_when_all_probes_fail(self):
        manager = make_manager(["old.example"])
        manager._fetch_upstream_domains = lambda: ["bad.example"]
        manager._probe_domain = lambda domain: False

        self.assertFalse(
            manager.refresh_domains_from_upstream(
                "failover", force=True, defer_if_busy=False
            )
        )
        self.assertEqual(
            manager.settings.option.client.domain["api"], ["old.example"]
        )
        self.assertIn("失败", manager.domain_refresh_status())

    def test_cooldown_blocks_repeated_refresh(self):
        manager = make_manager(["old.example"])
        manager._domain_refresh_at = time.monotonic()
        calls = []
        manager._fetch_upstream_domains = lambda: calls.append(1) or []

        self.assertFalse(manager.refresh_domains_from_upstream("failover"))
        self.assertEqual(calls, [])

    def test_single_flight_skips_concurrent_refresh(self):
        manager = make_manager(["old.example"])
        self.assertTrue(manager._domain_refresh_lock.acquire(blocking=False))
        try:
            self.assertFalse(
                manager.refresh_domains_from_upstream("manual", force=True)
            )
        finally:
            manager._domain_refresh_lock.release()

    def test_busy_refresh_is_deferred_until_download_ends(self):
        busy = {"value": True}
        manager = make_manager(["old.example"], busy=lambda: busy["value"])
        manager._fetch_upstream_domains = lambda: ["new.example"]
        manager._probe_domain = lambda domain: True

        self.assertTrue(manager.refresh_domains_from_upstream("manual", force=True))
        self.assertEqual(
            manager.settings.option.client.domain["api"], ["old.example"]
        )
        self.assertIn("下载结束后应用", manager.domain_refresh_status())

        busy["value"] = False
        manager.get_client()

        self.assertEqual(
            manager.settings.option.client.domain["api"],
            ["new.example", "old.example"],
        )
        self.assertIsNone(manager._pending_domains)

    def test_failover_exhaustion_triggers_upstream_refresh(self):
        manager = make_manager(["a.example", "b.example"])
        manager._domain_candidates = ["a.example", "b.example"]
        manager._domain_cursor = 2
        manager._fetch_upstream_domains = lambda: ["c.example"]
        manager._probe_domain = lambda domain: True

        self.assertTrue(manager.failover_domain())
        self.assertEqual(
            manager.settings.option.client.domain["api"],
            ["c.example", "a.example", "b.example"],
        )

    def test_failover_single_candidate_still_refreshes(self):
        manager = make_manager(["a.example"])
        manager._domain_candidates = ["a.example"]
        manager._domain_cursor = 0
        manager._fetch_upstream_domains = lambda: ["c.example"]
        manager._probe_domain = lambda domain: True

        self.assertTrue(manager.failover_domain())
        self.assertEqual(
            manager.settings.option.client.domain["api"],
            ["c.example", "a.example"],
        )

    def test_failover_without_new_domains_returns_false(self):
        manager = make_manager(["a.example", "b.example"])
        manager._domain_candidates = ["a.example", "b.example"]
        manager._domain_cursor = 2
        manager._fetch_upstream_domains = lambda: ["a.example", "b.example"]
        manager._probe_domain = lambda domain: True

        self.assertFalse(manager.failover_domain())
        self.assertEqual(
            manager.settings.option.client.domain["api"],
            ["a.example", "b.example"],
        )

    def test_normalize_host_filters_app_download_links(self):
        self.assertEqual(
            JmClientManager._normalize_host("18comic.vip"), "18comic.vip"
        )
        self.assertEqual(
            JmClientManager._normalize_host("jm365.xyz/ZNPJam"), ""
        )
        self.assertEqual(JmClientManager._normalize_host(""), "")

    def test_empty_html_domain_refreshes_on_first_client(self):
        """BUG-033 后续：HTML 空 domain 首条命令前先补一次域名。"""
        manager = make_manager([])
        manager.settings.client_type = "html"
        manager.settings.option.client.domain = {"html": []}
        calls = []
        manager.refresh_domains_from_upstream = (
            lambda trigger="failover", force=False, defer_if_busy=True:
            calls.append(trigger) or False
        )

        manager.get_client()

        self.assertEqual(calls, ["startup"])

    def test_empty_api_domain_does_not_refresh_on_client(self):
        manager = make_manager([])
        calls = []
        manager.refresh_domains_from_upstream = (
            lambda *a, **k: calls.append(1) or False
        )

        manager.get_client()

        self.assertEqual(calls, [])

    def test_status_reports_timer_setting(self):
        manager = make_manager(["a.example"])
        self.assertIn("定时刷新：关闭", manager.domain_refresh_status())

        manager.settings.domain_auto_refresh = True
        manager.settings.domain_refresh_interval = 7200
        self.assertIn("每 2 小时", manager.domain_refresh_status())

    def test_refresh_interval_has_minimum(self):
        manager = make_manager(["a.example"])
        manager.settings.domain_refresh_interval = 10

        self.assertEqual(manager._domain_refresh_interval(), 1800)
        self.assertEqual(manager._format_refresh_interval(), "30 分钟")

    def test_timer_loop_refreshes_with_timer_trigger(self):
        manager = make_manager(["a.example"])
        manager.settings.domain_auto_refresh = True
        manager._domain_refresh_interval = lambda: 0.01
        calls = []
        manager.refresh_domains_from_upstream = (
            lambda *a, **k: calls.append((a, k)) or False
        )

        async def run():
            task = asyncio.create_task(manager.domain_refresh_loop())
            for _ in range(100):
                await asyncio.sleep(0.01)
                if calls:
                    break
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

        asyncio.run(run())

        self.assertTrue(calls)
        self.assertEqual(calls[0][0][0], "timer")

    def test_timer_loop_exits_when_switch_disabled(self):
        manager = make_manager(["a.example"])
        manager.settings.domain_auto_refresh = False
        manager._domain_refresh_interval = lambda: 0.01
        calls = []
        manager.refresh_domains_from_upstream = (
            lambda *a, **k: calls.append(1) or False
        )

        async def run():
            task = asyncio.create_task(manager.domain_refresh_loop())
            await asyncio.sleep(0.1)
            self.assertTrue(task.done())

        asyncio.run(run())

        self.assertEqual(calls, [])

    def test_fresh_process_first_refresh_not_blocked_by_cooldown(self):
        """BUG-050：`_domain_refresh_at` 初始为 0.0。

        机器刚启动时 `time.monotonic()` 可能只有几百秒，`now - 0.0` 小于
        30 分钟冷却期，首次域名刷新会被误挡。
        """
        manager = make_manager(["old.example"])
        manager._domain_refresh_at = 0.0
        manager._fetch_upstream_domains = lambda: ["new.example"]
        manager._probe_domain = lambda domain: True
        manager._cached_client = FakeClient(["login.example"])

        self.assertTrue(manager.refresh_domains_from_upstream("startup"))

        self.assertEqual(
            manager.settings.option.client.domain["api"],
            ["new.example", "old.example"],
        )
        self.assertIsNone(manager._cached_client)


if __name__ == "__main__":
    unittest.main()
