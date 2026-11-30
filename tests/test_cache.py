import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent))

from astrbot_plugin_jmcomic.core.downloader import ProgressDownloader  # noqa: E402
from astrbot_plugin_jmcomic.services.cache import CacheService  # noqa: E402


class AlbumDirKeyTest(unittest.TestCase):
    def test_recorded_album_dir_is_scoped_by_storage_root(self):
        """不同 storage_dir 下相同漫画 ID 不能复用旧目录记录。"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "JM123"
            chapter = folder / "P1"
            chapter.mkdir(parents=True)
            (chapter / "00001.jpg").write_bytes(b"x")

            key = f"{root.resolve()}|123"
            ProgressDownloader._album_dirs[key] = str(folder)
            try:
                cache = CacheService(
                    SimpleNamespace(download_base_dir=root)
                )
                self.assertEqual(cache.find_album_dir("123"), folder)
            finally:
                ProgressDownloader._album_dirs.pop(key, None)


if __name__ == "__main__":
    unittest.main()
