import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent))

from astrbot_plugin_jmcomic.core import jmcompat  # noqa: E402
from astrbot_plugin_jmcomic.core.client import JmClientManager  # noqa: E402


class DomainFailoverTest(unittest.TestCase):
    def _manager(self, domains):
        class FakeOption:
            def __init__(self):
                self.client = SimpleNamespace(
                    domain={"api": list(domains)}
                )

        settings = SimpleNamespace(
            client_type="api",
            option=FakeOption(),
        )
        manager = object.__new__(JmClientManager)
        manager.settings = settings
        manager._client_lock = threading.RLock()
        manager._cached_client = object()
        manager._cached_at = 1.0
        manager._domain_candidates = list(domains)
        manager._domain_cursor = 0
        manager._jm_generation = jmcompat.generation()
        manager._domain_refresh_lock = threading.Lock()
        manager._domain_refresh_at = 0.0
        manager._domain_refresh_state = None
        manager._pending_domains = None
        manager._is_busy = lambda: False
        return manager, settings

    def test_failover_walks_candidates_and_invalidates_client(self):
        manager, settings = self._manager(
            ["a.example", "b.example", "c.example"]
        )

        self.assertTrue(manager.failover_domain())
        self.assertEqual(
            settings.option.client.domain["api"],
            ["b.example", "c.example"],
        )
        self.assertIsNone(manager._cached_client)
        self.assertEqual(manager._cached_at, 0.0)

        self.assertTrue(manager.failover_domain())
        self.assertEqual(settings.option.client.domain["api"], ["c.example"])

        self.assertFalse(manager.failover_domain())
        # 候选耗尽后恢复完整列表，供下一条命令重新尝试
        self.assertEqual(
            settings.option.client.domain["api"],
            ["a.example", "b.example", "c.example"],
        )

    def test_failover_clears_option_cache_registry(self):
        manager, settings = self._manager(["a.example", "b.example"])
        registry = jmcompat.attr(
            "CacheRegistry", module_name="jmcomic.jm_option"
        ) or jmcompat.attr("CacheRegistry")
        try:
            registry.REGISTRY[settings.option] = {"stale": "empty page_arr"}
            self.assertTrue(manager.failover_domain())
            self.assertNotIn(settings.option, registry.REGISTRY)

            # 候选耗尽恢复完整列表时也要清理，避免下一条命令复用空数据
            registry.REGISTRY[settings.option] = {"stale": "empty page_arr"}
            self.assertFalse(manager.failover_domain())
            self.assertNotIn(settings.option, registry.REGISTRY)
        finally:
            registry.REGISTRY.pop(settings.option, None)

    def test_single_domain_has_nothing_to_fail_over(self):
        manager, settings = self._manager(["only.example"])

        self.assertFalse(manager.failover_domain())
        self.assertEqual(settings.option.client.domain["api"], ["only.example"])


if __name__ == "__main__":
    unittest.main()
