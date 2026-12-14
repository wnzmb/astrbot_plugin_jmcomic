"""把长文本渲染成 PNG，供消息层以图片发送。

只做纯文本排版：自动换行、限制高度、超长拆图。找不到 CJK 字体或渲染
失败时返回 None，由发送层回退为文本（并继续做敏感词转拼音）。
"""

import hashlib
import io
import re
import threading
from collections import OrderedDict
from pathlib import Path

from astrbot.api import logger
from PIL import Image, ImageDraw, ImageFont


# 常见输出符号转成 CJK 字体里稳定存在的字符，避免 emoji 变豆腐块
_SYMBOL_MAP = {
    "🔍": "搜索",
    "⭐": "★",
    "📁": "▸",
    "📎": "文件",
    "💡": "提示",
    "✅": "✓",
    "⚠": "!",
    "❌": "×",
    "🔔": "通知",
    "📊": "统计",
    "⬇": "下载",
    "⏹": "停止",
    "🗑": "删除",
    "✏": "编辑",
    "📦": "移动",
    "📤": "导出",
    "📝": "日志",
    "🌐": "域名",
    "🔐": "登录",
    "🔄": "刷新",
    "📖": "帮助",
    "🎲": "随机",
    "📈": "进度",
    "🏆": "排行",
    "🧪": "测试",
    "🎉": "完成",
}
_EMOJI_RE = re.compile(
    "[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u200D]"
)


class TextImageRenderer:
    WIDTH = 900
    PADDING = 24
    FONT_SIZE = 22
    LINE_HEIGHT = 32
    MAX_HEIGHT = 4000
    MAX_IMAGES = 3
    BACKGROUND = (255, 255, 255)
    FOREGROUND = (32, 32, 32)
    ACCENT = (228, 228, 228)
    # 内容寻址的内存 LRU：相同文本只渲染一次；进程重启即释放
    CACHE_VERSION = 1
    CACHE_MAX_ENTRIES = 64
    CACHE_MAX_BYTES = 64 * 1024 * 1024

    def __init__(self, settings):
        self.settings = settings
        self._font = None
        self._font_path = None
        self._font_mtime_ns = 0
        self._font_checked = False
        self._warned = False
        self._cache = OrderedDict()
        self._cache_bytes = 0
        self._cache_lock = threading.Lock()
        self._cache_hits = 0
        self._cache_misses = 0

    def enabled(self):
        return bool(getattr(self.settings, "output_image", False))

    def _font_candidates(self):
        configured = str(
            getattr(self.settings, "output_image_font", "") or ""
        ).strip()
        if configured:
            yield configured
        yield from (
            r"C:\Windows\Fonts\msyh.ttc",
            r"C:\Windows\Fonts\msyhbd.ttc",
            r"C:\Windows\Fonts\simhei.ttf",
            r"C:\Windows\Fonts\simsun.ttc",
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
            "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
            "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/System/Library/Fonts/PingFang.ttc",
        )

    def _load_font(self):
        if self._font is not None:
            return self._font
        if self._font_checked:
            return None
        self._font_checked = True
        for path in self._font_candidates():
            try:
                if not Path(path).is_file():
                    continue
                self._font = ImageFont.truetype(path, self.FONT_SIZE)
                self._font_path = path
                try:
                    self._font_mtime_ns = Path(path).stat().st_mtime_ns
                except OSError:
                    self._font_mtime_ns = 0
                logger.info(f"文本转图片字体: {path}")
                return self._font
            except Exception as e:
                logger.debug(f"加载字体失败 {path}: {e}")
        if not self._warned:
            self._warned = True
            logger.warning(
                "未找到可用的 CJK 字体，文本转图片已回退为文本输出；"
                "可在插件配置 output_image_font 指定字体路径"
            )
        return None

    @staticmethod
    def _prepare_text(text):
        text = str(text).replace("\ufe0f", "")
        for symbol, replacement in _SYMBOL_MAP.items():
            text = text.replace(symbol.replace("\ufe0f", ""), replacement)
        return _EMOJI_RE.sub("", text)

    def _wrap(self, text, font):
        max_width = self.WIDTH - self.PADDING * 2
        lines = []
        for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
            if not raw:
                lines.append("")
                continue
            current = ""
            width = 0.0
            for char in raw:
                char_width = font.getlength(char)
                if current and width + char_width > max_width:
                    lines.append(current)
                    current = char
                    width = char_width
                else:
                    current += char
                    width += char_width
            lines.append(current)
        return lines

    def _render_page(self, lines, font):
        height = max(self.LINE_HEIGHT, len(lines) * self.LINE_HEIGHT)
        height += self.PADDING * 2
        image = Image.new("RGB", (self.WIDTH, height), self.BACKGROUND)
        draw = ImageDraw.Draw(image)
        draw.rectangle([0, 0, self.WIDTH, 4], fill=self.ACCENT)
        y = self.PADDING
        for line in lines:
            draw.text((self.PADDING, y), line, font=font, fill=self.FOREGROUND)
            y += self.LINE_HEIGHT
        buffer = io.BytesIO()
        image.save(buffer, format="PNG", optimize=True)
        return buffer.getvalue()

    def _cache_key(self, text):
        raw = "|".join(
            [
                str(self.CACHE_VERSION),
                str(self.WIDTH),
                str(self.FONT_SIZE),
                str(self.LINE_HEIGHT),
                str(self._font_path or ""),
                str(self._font_mtime_ns),
                str(text),
            ]
        )
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def clear_cache(self):
        with self._cache_lock:
            self._cache.clear()
            self._cache_bytes = 0
            self._cache_hits = 0
            self._cache_misses = 0

    def cache_stats(self):
        with self._cache_lock:
            return {
                "entries": len(self._cache),
                "bytes": self._cache_bytes,
                "hits": self._cache_hits,
                "misses": self._cache_misses,
            }

    def _cache_get(self, key):
        with self._cache_lock:
            images = self._cache.get(key)
            if images is None:
                self._cache_misses += 1
                return None
            self._cache.move_to_end(key)
            self._cache_hits += 1
            return images

    def _cache_put(self, key, images):
        size = sum(len(png) for png in images)
        if size <= 0 or size > self.CACHE_MAX_BYTES:
            return
        with self._cache_lock:
            if key in self._cache:
                return
            self._cache[key] = images
            self._cache_bytes += size
            while (
                len(self._cache) > self.CACHE_MAX_ENTRIES
                or self._cache_bytes > self.CACHE_MAX_BYTES
            ):
                _old_key, old_images = self._cache.popitem(last=False)
                self._cache_bytes -= sum(len(png) for png in old_images)

    def render(self, text):
        """返回 PNG bytes 列表；不可渲染时返回 None。"""
        if not self.enabled() or not text or not str(text).strip():
            return None
        font = self._load_font()
        if font is None:
            return None
        text = str(text)
        key = self._cache_key(text)
        cached = self._cache_get(key)
        if cached is not None:
            return cached
        try:
            prepared = self._prepare_text(text)
            lines = self._wrap(prepared, font)
            per_page = max(
                1, (self.MAX_HEIGHT - self.PADDING * 2) // self.LINE_HEIGHT
            )
            pages = [
                lines[i:i + per_page]
                for i in range(0, len(lines), per_page)
            ] or [[]]
            truncated = len(pages) > self.MAX_IMAGES
            pages = pages[:self.MAX_IMAGES]
            if truncated:
                last = pages[-1]
                if len(last) >= per_page:
                    last = last[:-1]
                last.append("…（内容过长，已截断）")
            images = [self._render_page(page, font) for page in pages]
            self._cache_put(key, images)
            return images
        except Exception as e:
            logger.warning(f"文本转图片失败，回退文本输出: {e}")
            return None
