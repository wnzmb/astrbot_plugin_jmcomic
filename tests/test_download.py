import asyncio
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent))

from astrbot_plugin_jmcomic.services.cache import CacheService  # noqa: E402
from astrbot_plugin_jmcomic.services.download import DownloadService  # noqa: E402


class NoDetailClient:
    def get_client(self):
        raise AssertionError("page_count 已知时不应再请求详情")


class DownloadCompleteTest(unittest.TestCase):
    def test_page_count_avoids_detail_request(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for index in range(1, 6):
                (folder / f"{index:05}.jpg").write_bytes(b"x")
            settings = SimpleNamespace(download_base_dir=folder)
            service = DownloadService(
                settings, NoDetailClient(), CacheService(settings), None
            )
            photo = SimpleNamespace(photo_id="1", page_arr=None, page_count=5)
            self.assertTrue(asyncio.run(service.is_photo_complete(photo, folder)))

    def test_incomplete_when_page_count_larger(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for index in range(1, 6):
                (folder / f"{index:05}.jpg").write_bytes(b"x")
            settings = SimpleNamespace(download_base_dir=folder)
            service = DownloadService(
                settings, NoDetailClient(), CacheService(settings), None
            )
            photo = SimpleNamespace(photo_id="1", page_arr=None, page_count=6)
            self.assertFalse(asyncio.run(service.is_photo_complete(photo, folder)))

    def test_prefix_cache_complete_with_page_limit(self):
        """BUG-030：页段只缓存 1..N 前缀时，按 N 判定完整，避免重复下载整话。"""
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for index in range(1, 51):
                (folder / f"{index:05}.jpg").write_bytes(b"x")
            settings = SimpleNamespace(download_base_dir=folder)
            service = DownloadService(
                settings, NoDetailClient(), CacheService(settings), None
            )
            photo = SimpleNamespace(
                photo_id="1", page_arr=[f"{i:05}.webp" for i in range(1390)],
                page_count=1390,
            )
            self.assertFalse(asyncio.run(service.is_photo_complete(photo, folder)))
            self.assertTrue(
                asyncio.run(
                    service.is_photo_complete(photo, folder, max_page=50)
                )
            )

    def test_album_cache_ready_ignores_inflated_album_page_count(self):
        """BUG-034：album.page_count 虚高时不能把完整逐章缓存判成缺失。"""
        class FakeCache:
            def album_cache_complete(self, folder, chapters):
                return True

            def chapter_dir(self, photo, album_dir=None):
                return Path(album_dir) / str(photo.photo_id)

            def chapter_images(self, chapter):
                return [f"{index:05}.jpg" for index in range(175)]

        service = DownloadService(SimpleNamespace(), None, FakeCache(), None)
        chapters = [SimpleNamespace(photo_id="1")]

        self.assertTrue(
            service.album_cache_ready(
                Path("x"), chapters, expected_pages=185
            )
        )

    def test_album_cache_ready_requires_each_chapter_complete(self):
        class FakeCache:
            def album_cache_complete(self, folder, chapters):
                return False

        service = DownloadService(SimpleNamespace(), None, FakeCache(), None)

        self.assertFalse(service.album_cache_ready(Path("x"), [object()]))

    def test_should_skip_image_beyond_page_limit(self):
        from astrbot_plugin_jmcomic.core.downloader import _should_skip_image

        self.assertFalse(_should_skip_image(SimpleNamespace(index=1), None))
        self.assertFalse(_should_skip_image(SimpleNamespace(index=50), 50))
        self.assertTrue(_should_skip_image(SimpleNamespace(index=51), 50))
        self.assertFalse(_should_skip_image(SimpleNamespace(index=-1), 50))
        self.assertFalse(_should_skip_image(SimpleNamespace(index="x"), 50))

    def test_ensure_photo_downloaded_uses_custom_downloader_and_limit(self):
        """BUG-030 回归：单章下载必须用 ProgressDownloader，否则 page_limit 不生效。"""
        from unittest import mock

        from astrbot_plugin_jmcomic.core.downloader import _PAGE_LIMIT

        class FakeJm:
            def __init__(self):
                self.limits = []
                self.kwargs = []

            def DownloadControl(self):
                class _Control:
                    def cancel(self, reason=""):
                        return True

                return _Control()

            async def download_photo_async(self, photo_id, option, **kwargs):
                self.limits.append(_PAGE_LIMIT.get())
                self.kwargs.append(kwargs)
                detail = SimpleNamespace(photo_id=photo_id, page_arr=["1"], name="x")
                return SimpleNamespace(detail=detail, duration=0)

        class FakeClient:
            def current_option(self):
                return None

            def failover_domain(self):
                return False

        with tempfile.TemporaryDirectory() as tmp:
            settings = SimpleNamespace(
                download_base_dir=Path(tmp),
                download_retry_times=1,
                download_retry_interval=0,
            )
            service = DownloadService(
                settings, FakeClient(), CacheService(settings), None
            )
            photo = SimpleNamespace(photo_id="1", page_arr=None, page_count=0)
            fake = FakeJm()
            from astrbot_plugin_jmcomic.core import jmcompat as real_compat

            real_module = real_compat.module

            def fake_module(name="jmcomic"):
                if name == "jmcomic":
                    return fake
                return real_module(name)

            with mock.patch(
                "astrbot_plugin_jmcomic.services.download.jmcompat.module",
                side_effect=fake_module,
            ), mock.patch.object(
                service, "is_photo_complete", return_value=False
            ), mock.patch.object(
                service.cache, "chapter_dir", return_value=Path(tmp)
            ), mock.patch.object(
                service.cache, "album_dir_has_images", return_value=True
            ):
                asyncio.run(service.ensure_photo_downloaded(photo, max_page=50))

        self.assertEqual(fake.limits, [50])
        self.assertIn("downloader", fake.kwargs[0])
        self.assertEqual(fake.kwargs[0]["downloader"].__name__, "JmProgressDownloader")
        self.assertIn("control", fake.kwargs[0])

    def test_empty_images_switch_domain_and_retry(self):
        """空图片目录视为域名坏节点，切换域名后重试单章下载。"""
        from astrbot_plugin_jmcomic.core.downloader import ProgressDownloader

        class FakeJm:
            def __init__(self, chapter_dir):
                self.chapter_dir = chapter_dir
                self.calls = 0

            def DownloadControl(self):
                class _Control:
                    def cancel(self, reason=""):
                        return True

                return _Control()

            async def download_photo_async(self, photo_id, option, **kwargs):
                self.calls += 1
                if self.calls >= 2:
                    (self.chapter_dir / "00001.jpg").write_bytes(b"x")
                detail = SimpleNamespace(photo_id=photo_id, page_arr=["1"], name="x")
                return SimpleNamespace(detail=detail)

        class FakeClient:
            def __init__(self):
                self.failovers = 0

            def current_option(self):
                return None

            def failover_domain(self):
                if self.failovers == 0:
                    self.failovers += 1
                    return True
                return False

        class FakeCache:
            def __init__(self, chapter):
                self.chapter = chapter

            def chapter_dir(self, photo, album_dir=None):
                return self.chapter

            def album_dir_has_images(self, folder):
                return any(Path(folder).glob("*.jpg"))

        with tempfile.TemporaryDirectory() as tmp:
            chapter = Path(tmp) / "chapter"
            chapter.mkdir()
            settings = SimpleNamespace(
                download_base_dir=Path(tmp),
                download_retry_times=1,
                download_retry_interval=0,
            )
            fake = FakeJm(chapter)
            fake_client = FakeClient()
            service = DownloadService(
                settings, fake_client, FakeCache(chapter), None
            )
            photo = SimpleNamespace(photo_id="1", page_arr=None, page_count=0)

            from astrbot_plugin_jmcomic.core import jmcompat as real_compat

            real_module = real_compat.module

            def fake_module(name="jmcomic"):
                if name == "jmcomic":
                    return fake
                return real_module(name)

            with mock.patch(
                "astrbot_plugin_jmcomic.services.download.jmcompat.module",
                side_effect=fake_module,
            ), mock.patch.object(
                service, "is_photo_complete", return_value=False
            ), mock.patch.object(
                ProgressDownloader, "current_impl", return_value=object
            ):
                folder = asyncio.run(service.ensure_photo_downloaded(photo))

            self.assertEqual(folder, chapter)
            self.assertEqual(fake.calls, 2)
            self.assertEqual(fake_client.failovers, 1)
            self.assertTrue((chapter / "00001.jpg").exists())

    def test_auth_expired_refreshes_and_retries(self):
        """2.7.15 登录过期异常：刷新客户端后重试，而不是直接失败。"""
        from astrbot_plugin_jmcomic.core import jmcompat as real_compat
        from astrbot_plugin_jmcomic.core.downloader import ProgressDownloader

        class AuthExpired(Exception):
            pass

        class FakeJm:
            def __init__(self, chapter_dir):
                self.chapter_dir = chapter_dir
                self.calls = 0

            def DownloadControl(self):
                class _Control:
                    def cancel(self, reason=""):
                        return True

                return _Control()

            async def download_photo_async(self, photo_id, option, **kwargs):
                self.calls += 1
                if self.calls == 1:
                    raise AuthExpired("未登录或登录状态已失效")
                (self.chapter_dir / "00001.jpg").write_bytes(b"x")
                detail = SimpleNamespace(photo_id=photo_id, page_arr=["1"], name="x")
                return SimpleNamespace(detail=detail)

        class FakeClient:
            def __init__(self):
                self.refreshes = 0

            def current_option(self):
                return None

            def refresh_client(self):
                self.refreshes += 1
                return object()

            def failover_domain(self):
                return False

        class FakeCache:
            def __init__(self, chapter):
                self.chapter = chapter

            def chapter_dir(self, photo, album_dir=None):
                return self.chapter

            def album_dir_has_images(self, folder):
                return any(Path(folder).glob("*.jpg"))

        with tempfile.TemporaryDirectory() as tmp:
            chapter = Path(tmp) / "chapter"
            chapter.mkdir()
            settings = SimpleNamespace(
                download_base_dir=Path(tmp),
                download_retry_times=1,
                download_retry_interval=0,
            )
            fake = FakeJm(chapter)
            fake_client = FakeClient()
            service = DownloadService(
                settings, fake_client, FakeCache(chapter), None
            )
            photo = SimpleNamespace(photo_id="1", page_arr=None, page_count=0)

            real_module = real_compat.module
            real_exceptions = real_compat.exceptions

            def fake_module(name="jmcomic"):
                if name == "jmcomic":
                    return fake
                return real_module(name)

            def fake_exceptions(*names):
                if "AuthExpiredException" in names:
                    return (AuthExpired,)
                return real_exceptions(*names)

            with mock.patch(
                "astrbot_plugin_jmcomic.services.download.jmcompat.module",
                side_effect=fake_module,
            ), mock.patch(
                "astrbot_plugin_jmcomic.services.download.jmcompat.exceptions",
                side_effect=fake_exceptions,
            ), mock.patch.object(
                service, "is_photo_complete", return_value=False
            ), mock.patch.object(
                ProgressDownloader, "current_impl", return_value=object
            ):
                folder = asyncio.run(service.ensure_photo_downloaded(photo))

            self.assertEqual(folder, chapter)
            self.assertEqual(fake.calls, 2)
            self.assertEqual(fake_client.refreshes, 1)

    def test_response_unexpected_switches_domain_and_retries(self):
        """自定义坏域名抛 ResponseUnexpectedException 时切换域名重试（§28.8）。"""
        from astrbot_plugin_jmcomic.core import jmcompat as real_compat
        from astrbot_plugin_jmcomic.core.downloader import ProgressDownloader

        class ResponseUnexpected(Exception):
            pass

        class FakeJm:
            def __init__(self, chapter_dir):
                self.chapter_dir = chapter_dir
                self.calls = 0

            def DownloadControl(self):
                class _Control:
                    def cancel(self, reason=""):
                        return True

                return _Control()

            async def download_photo_async(self, photo_id, option, **kwargs):
                self.calls += 1
                if self.calls == 1:
                    raise ResponseUnexpected("HTTP 404")
                (self.chapter_dir / "00001.jpg").write_bytes(b"x")
                detail = SimpleNamespace(photo_id=photo_id, page_arr=["1"], name="x")
                return SimpleNamespace(detail=detail)

        class FakeClient:
            def __init__(self):
                self.failovers = 0

            def current_option(self):
                return None

            def refresh_client(self):
                raise AssertionError("响应异常不是登录过期，不应重新登录")

            def failover_domain(self):
                if self.failovers == 0:
                    self.failovers += 1
                    return True
                return False

        class FakeCache:
            def __init__(self, chapter):
                self.chapter = chapter

            def chapter_dir(self, photo, album_dir=None):
                return self.chapter

            def album_dir_has_images(self, folder):
                return any(Path(folder).glob("*.jpg"))

        with tempfile.TemporaryDirectory() as tmp:
            chapter = Path(tmp) / "chapter"
            chapter.mkdir()
            settings = SimpleNamespace(
                download_base_dir=Path(tmp),
                download_retry_times=1,
                download_retry_interval=0,
            )
            fake = FakeJm(chapter)
            fake_client = FakeClient()
            service = DownloadService(
                settings, fake_client, FakeCache(chapter), None
            )
            photo = SimpleNamespace(photo_id="1", page_arr=None, page_count=0)

            real_module = real_compat.module
            real_exceptions = real_compat.exceptions

            def fake_module(name="jmcomic"):
                if name == "jmcomic":
                    return fake
                return real_module(name)

            def fake_exceptions(*names):
                if "ResponseUnexpectedException" in names:
                    return (ResponseUnexpected,)
                return real_exceptions(*names)

            with mock.patch(
                "astrbot_plugin_jmcomic.services.download.jmcompat.module",
                side_effect=fake_module,
            ), mock.patch(
                "astrbot_plugin_jmcomic.services.download.jmcompat.exceptions",
                side_effect=fake_exceptions,
            ), mock.patch.object(
                service, "is_photo_complete", return_value=False
            ), mock.patch.object(
                ProgressDownloader, "current_impl", return_value=object
            ):
                folder = asyncio.run(service.ensure_photo_downloaded(photo))

            self.assertEqual(folder, chapter)
            self.assertEqual(fake.calls, 2)
            self.assertEqual(fake_client.failovers, 1)

    def test_album_empty_images_switch_domain_and_retry(self):
        """整本下载 0 图时同样切换域名重试，而不是报“找不到目录”。"""
        from astrbot_plugin_jmcomic.core.downloader import ProgressDownloader

        class FakeCache:
            def __init__(self, root):
                self.root = root
                self.folder = None

            def find_album_dir(self, album_id):
                if self.folder is not None and any(self.folder.glob("*.jpg")):
                    return self.folder
                return None

            def album_dir_has_images(self, folder):
                return folder is not None and any(Path(folder).glob("*.jpg"))

            def album_cache_complete(self, folder, chapters):
                return self.album_dir_has_images(folder)

        class FakeJm:
            def __init__(self, cache):
                self.cache = cache
                self.calls = 0

            def DownloadControl(self):
                class _Control:
                    def cancel(self, reason=""):
                        return True

                return _Control()

            async def download_album_async(self, album_id, option, **kwargs):
                self.calls += 1
                if self.calls >= 2:
                    folder = Path(self.cache.root) / "JM1"
                    folder.mkdir(exist_ok=True)
                    (folder / "00001.jpg").write_bytes(b"x")
                    self.cache.folder = folder

        class FakeClient:
            def __init__(self):
                self.failovers = 0

            def current_option(self):
                return None

            def failover_domain(self):
                if self.failovers == 0:
                    self.failovers += 1
                    return True
                return False

        class FakeMessaging:
            @staticmethod
            def plain(event, text):
                return text

        with tempfile.TemporaryDirectory() as tmp:
            cache = FakeCache(Path(tmp))
            settings = SimpleNamespace(
                download_retry_times=1,
                download_retry_interval=0,
            )
            fake = FakeJm(cache)
            fake_client = FakeClient()
            service = DownloadService(
                settings, fake_client, cache, FakeMessaging()
            )
            holder = {}

            from astrbot_plugin_jmcomic.core import jmcompat as real_compat

            real_module = real_compat.module

            def fake_module(name="jmcomic"):
                if name == "jmcomic":
                    return fake
                return real_module(name)

            async def run():
                messages = []
                async for message in service.download_album_progress(
                    None, "1", holder
                ):
                    messages.append(message)
                return messages

            with mock.patch(
                "astrbot_plugin_jmcomic.services.download.jmcompat.module",
                side_effect=fake_module,
            ), mock.patch.object(
                ProgressDownloader, "current_impl", return_value=object
            ):
                messages = asyncio.run(run())

            self.assertEqual(fake.calls, 2)
            self.assertEqual(fake_client.failovers, 1)
            self.assertEqual(holder["dir"], cache.folder)
            self.assertTrue(any("切换域名重试" in message for message in messages))


    def test_album_response_unexpected_switches_domain_and_retries(self):
        """整本下载遇到坏节点响应异常时切换域名重试（§34.1）。"""
        from astrbot_plugin_jmcomic.core import jmcompat as real_compat
        from astrbot_plugin_jmcomic.core.downloader import ProgressDownloader

        class ResponseUnexpected(Exception):
            pass

        class FakeCache:
            def __init__(self, root):
                self.root = root
                self.folder = None

            def find_album_dir(self, album_id):
                if self.folder is not None and any(self.folder.glob("*.jpg")):
                    return self.folder
                return None

            def album_dir_has_images(self, folder):
                return folder is not None and any(Path(folder).glob("*.jpg"))

            def album_cache_complete(self, folder, chapters):
                return self.album_dir_has_images(folder)

        class FakeJm:
            def __init__(self, cache):
                self.cache = cache
                self.calls = 0

            def DownloadControl(self):
                class _Control:
                    def cancel(self, reason=""):
                        return True

                return _Control()

            async def download_album_async(self, album_id, option, **kwargs):
                self.calls += 1
                if self.calls == 1:
                    raise ResponseUnexpected("HTTP 404")
                folder = Path(self.cache.root) / "JM1"
                folder.mkdir(exist_ok=True)
                (folder / "00001.jpg").write_bytes(b"x")
                self.cache.folder = folder

        class FakeClient:
            def __init__(self):
                self.failovers = 0

            def current_option(self):
                return None

            def failover_domain(self):
                if self.failovers == 0:
                    self.failovers += 1
                    return True
                return False

        class FakeMessaging:
            @staticmethod
            def plain(event, text):
                return text

        with tempfile.TemporaryDirectory() as tmp:
            cache = FakeCache(Path(tmp))
            settings = SimpleNamespace(
                download_retry_times=1,
                download_retry_interval=0,
            )
            fake = FakeJm(cache)
            fake_client = FakeClient()
            service = DownloadService(
                settings, fake_client, cache, FakeMessaging()
            )
            holder = {}

            real_module = real_compat.module
            real_exceptions = real_compat.exceptions

            def fake_module(name="jmcomic"):
                if name == "jmcomic":
                    return fake
                return real_module(name)

            def fake_exceptions(*names):
                if "ResponseUnexpectedException" in names:
                    return (ResponseUnexpected,)
                return real_exceptions(*names)

            async def run():
                messages = []
                async for message in service.download_album_progress(
                    None, "1", holder
                ):
                    messages.append(message)
                return messages

            with mock.patch(
                "astrbot_plugin_jmcomic.services.download.jmcompat.module",
                side_effect=fake_module,
            ), mock.patch(
                "astrbot_plugin_jmcomic.services.download.jmcompat.exceptions",
                side_effect=fake_exceptions,
            ), mock.patch.object(
                ProgressDownloader, "current_impl", return_value=object
            ):
                messages = asyncio.run(run())

            self.assertEqual(fake.calls, 2)
            self.assertEqual(fake_client.failovers, 1)
            self.assertEqual(holder["dir"], cache.folder)
            self.assertTrue(any("响应异常" in message for message in messages))


if __name__ == "__main__":
    unittest.main()
