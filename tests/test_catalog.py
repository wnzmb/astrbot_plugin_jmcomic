import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent))

from astrbot_plugin_jmcomic.services.catalog import (  # noqa: E402
    CatalogService,
    get_album_detail_compat,
)


class RedirectAwareClient:
    """模拟 jmcomic 2.7.10+ 的 API 客户端，记录 allow_redirect 传参。"""

    def __init__(self):
        self.calls = []

    def get_album_detail(self, album_id, allow_redirect=True):
        self.calls.append((str(album_id), allow_redirect))
        return f"album-{album_id}"


class LegacyClient:
    """模拟旧版库或 HTML 客户端：没有 allow_redirect 参数。"""

    def __init__(self):
        self.calls = []

    def get_album_detail(self, album_id):
        self.calls.append((str(album_id), None))
        return f"legacy-{album_id}"


class FakeAlbum:
    def __init__(self, album_id, series_id=None, authors=None, tags=None, photo_ids=()):
        self.album_id = str(album_id)
        if series_id is not None:
            self.series_id = str(series_id)
        self.authors = list(authors or [])
        self.tags = list(tags or [])
        self._photos = [SimpleNamespace(photo_id=str(pid)) for pid in photo_ids]

    def __iter__(self):
        return iter(self._photos)


class AlbumRedirectCompatTest(unittest.TestCase):
    def test_disables_redirect_for_new_client(self):
        client = RedirectAwareClient()
        result = get_album_detail_compat(client, "275013")
        self.assertEqual(result, "album-275013")
        self.assertEqual(client.calls, [("275013", False)])

    def test_falls_back_when_client_lacks_parameter(self):
        client = LegacyClient()
        result = get_album_detail_compat(client, "275013")
        self.assertEqual(result, "legacy-275013")
        self.assertEqual(client.calls, [("275013", None)])


class ChapterAlbumDetectionTest(unittest.TestCase):
    def test_series_id_marks_chapter_album(self):
        # 章节 ID：series_id 指向父本，即使 authors/tags 正常也能识别
        album = FakeAlbum(
            "275013", series_id="43164", authors=["甘诘留太"], photo_ids=["275013"]
        )
        self.assertTrue(CatalogService.looks_like_chapter_album(album))

    def test_normal_album_series_id_equals_album_id(self):
        album = FakeAlbum(
            "43164", series_id="43164", authors=["甘诘留太"], photo_ids=["43164"]
        )
        self.assertFalse(CatalogService.looks_like_chapter_album(album))

    def test_single_chapter_album_with_series_zero(self):
        album = FakeAlbum("1484418", series_id="0", photo_ids=["1484418"])
        self.assertFalse(CatalogService.looks_like_chapter_album(album))

    def test_legacy_album_without_series_id_uses_old_heuristics(self):
        album = FakeAlbum(
            "275013", authors=["filename"], tags=["filename"], photo_ids=["43164"]
        )
        self.assertTrue(CatalogService.looks_like_chapter_album(album))

    def test_none_album_is_not_chapter(self):
        self.assertFalse(CatalogService.looks_like_chapter_album(None))

    def test_parent_id_prefers_series_id(self):
        album = FakeAlbum("275013", series_id="43164", photo_ids=["275013"])
        self.assertEqual(
            CatalogService.chapter_album_parent_id(album, "275013"), "43164"
        )

    def test_parent_id_falls_back_to_first_photo(self):
        album = FakeAlbum("275013", series_id="0", photo_ids=["43164", "274971"])
        self.assertEqual(
            CatalogService.chapter_album_parent_id(album, "275013"), "43164"
        )

    def test_parent_id_empty_for_normal_album(self):
        album = FakeAlbum("43164", series_id="43164", photo_ids=["43164"])
        self.assertEqual(CatalogService.chapter_album_parent_id(album, "43164"), "")


if __name__ == "__main__":
    unittest.main()


class FakeMetaCache:
    """内存 metadata/cache，用于验证 save_target_metadata 的页数写入。"""

    def __init__(self):
        self.data = {}
        self.image_count = 0

    def read_metadata(self, folder):
        return dict(self.data.get(str(folder), {}))

    def write_metadata(self, folder, data):
        self.data[str(folder)] = dict(data)
        return True

    def chapter_dir(self, photo, album_dir=None):
        return Path(str(album_dir)) / str(photo.photo_id)

    def chapter_images(self, folder):
        return [
            Path(folder) / f"{index:05}.jpg"
            for index in range(1, self.image_count + 1)
        ]

    @staticmethod
    def known_photo_position(photo, folder=None, album_dir=None):
        return None


class FakeMetaText:
    @staticmethod
    def safe_text(value, _convert=False):
        return str(value)


class MetadataPageCountTest(unittest.TestCase):
    def _service(self, cache):
        settings = SimpleNamespace(convert_title=False)
        return CatalogService(settings, cache, FakeMetaText())

    def _photo(self, page_count=0, from_cache=False):
        photo = SimpleNamespace(
            photo_id="1", name="第1话", page_arr=None, page_count=page_count
        )
        if from_cache:
            photo._page_count_from_cache = True
        return photo

    def test_partial_download_keeps_previous_server_page_count(self):
        """BUG-046：页段下载不能把旧缓存里正确的服务端页数删掉。"""
        cache = FakeMetaCache()
        cache.image_count = 48
        album_dir = Path("/fake/album")
        cache.data[str(album_dir)] = {
            "chapters": [{"photo_id": "1", "page_count": 1390}]
        }
        cache.data[str(album_dir / "1")] = {"page_count": 1390}

        self._service(cache).save_target_metadata(
            None, "43164", [self._photo()], album_dir,
            selected_photos=[self._photo()], allow_cache_pages=False,
        )

        chapter = cache.read_metadata(album_dir / "1")
        album = cache.read_metadata(album_dir)
        self.assertEqual(chapter["page_count"], 1390)
        self.assertEqual(album["chapters"][0]["page_count"], 1390)

    def test_partial_download_without_previous_count_stays_unknown(self):
        """旧 metadata 本身没有页数时，仍然保持未知，不凭空写值。"""
        cache = FakeMetaCache()
        cache.image_count = 10
        album_dir = Path("/fake/album")

        self._service(cache).save_target_metadata(
            None, "43164", [self._photo()], album_dir,
            selected_photos=[self._photo()], allow_cache_pages=False,
        )

        self.assertNotIn("page_count", cache.read_metadata(album_dir / "1"))

    def test_server_page_count_is_kept(self):
        cache = FakeMetaCache()
        album_dir = Path("/fake/album")

        self._service(cache).save_target_metadata(
            None, "43164", [self._photo(page_count=1390)], album_dir,
            selected_photos=[self._photo(page_count=1390)],
            allow_cache_pages=False,
        )

        self.assertEqual(
            cache.read_metadata(album_dir / "1")["page_count"], 1390
        )

    def test_full_download_can_use_cached_image_count(self):
        cache = FakeMetaCache()
        cache.image_count = 48
        album_dir = Path("/fake/album")

        self._service(cache).save_target_metadata(
            None, "43164", [self._photo()], album_dir,
            selected_photos=[self._photo()], allow_cache_pages=True,
        )

        self.assertEqual(
            cache.read_metadata(album_dir / "1")["page_count"], 48
        )

    def test_cache_derived_count_is_not_trusted_for_segment(self):
        cache = FakeMetaCache()
        cache.image_count = 48
        album_dir = Path("/fake/album")
        photo = self._photo(page_count=48, from_cache=True)

        self._service(cache).save_target_metadata(
            None, "43164", [photo], album_dir,
            selected_photos=[photo], allow_cache_pages=False,
        )

        self.assertNotIn(
            "page_count", cache.read_metadata(album_dir / "1")
        )


if __name__ == "__main__":
    unittest.main()
