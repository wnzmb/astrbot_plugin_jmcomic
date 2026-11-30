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
        settings = SimpleNamespace(
            client_type="api",
            option=SimpleNamespace(
                client=SimpleNamespace(domain={"api": list(domains)})
            ),
        )
        manager = object.__new__(JmClientManager)
        manager.settings = settings
        manager._client_lock = threading.RLock()
        manager._cached_client = object()
        manager._cached_at = 1.0
        manager._domain_candidates = list(domains)
        manager._domain_cursor = 0
        manager._jm_generation = jmcompat.generation()
        return manager, settings

    def test_failover_walks_candidates_and_invalidates_client(self):
        manager, settings = self._manager(
            ["a.example", "b.example", "c.example"]
        )

        self.assertTrue(manager.failover_domain())
        self.assertEqual(settings.option.client.domain["api"], ["b.example"])
        self.assertIsNone(manager._cached_client)
        self.assertEqual(manager._cached_at, 0.0)

        self.assertTrue(manager.failover_domain())
        self.assertEqual(settings.option.client.domain["api"], ["c.example"])

        self.assertFalse(manager.failover_domain())
        self.assertEqual(settings.option.client.domain["api"], ["c.example"])

    def test_single_domain_has_nothing_to_fail_over(self):
        manager, settings = self._manager(["only.example"])

        self.assertFalse(manager.failover_domain())
        self.assertEqual(settings.option.client.domain["api"], ["only.example"])


if __name__ == "__main__":
    unittest.main()
