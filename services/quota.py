"""文件发送限额：内存为准、合并落盘的 send_limits.json 统计。"""

import asyncio
import json
import os
import threading
import time
from datetime import datetime, timedelta

from astrbot.api import logger


class FileQuotaService:
    """统计每日/每小时的文件发送额度。

    旧实现在每发一个文件时「全量读 + 全量写」send_limits.json：实测 300 条
    记录时单次 39ms，发 100 个文件累计 3.9 秒。这里把权威数据放内存，落盘
    按「0.5 秒或累计 20 条」合并，单次降到微秒级。

    崩溃最多丢失最后一小批计数，方向只会让额度略宽，不会误判超额。
    """

    FLUSH_DEBOUNCE_SECONDS = 0.5
    FLUSH_PENDING_COUNT = 20

    def __init__(self, settings):
        self.settings = settings
        self._lock = threading.RLock()
        # 内存中的权威计数；None 表示尚未从磁盘加载
        self._times = None
        self._dirty = False
        self._pending = 0
        # 基准必须是构造时刻：写成 0.0 时，与 time.monotonic() 相减会立刻
        # 超过 0.5 秒防抖窗口，导致第一次计数总是马上落盘（同 BUG-050 成因）。
        self._last_flush = time.monotonic()

    # ========== 磁盘读写 ==========
    def _read_file(self):
        try:
            data = json.loads(self.settings.send_state_file.read_text(encoding="utf-8"))
            times = data.get("times", []) if isinstance(data, dict) else []
            result = []
            for item in times:
                try:
                    result.append(datetime.strptime(str(item), "%Y-%m-%dT%H:%M:%S"))
                except Exception:
                    continue
            return result
        except Exception:
            return []

    def _write_file(self, times):
        """原子写入并同步内存；失败只记录日志，不影响发送。"""
        try:
            path = self.settings.send_state_file
            payload = {"times": [t.strftime("%Y-%m-%dT%H:%M:%S") for t in times]}
            tmp = path.with_name(path.name + ".tmp")
            tmp.write_text(json.dumps(payload), encoding="utf-8")
            os.replace(tmp, path)
            self._times = times
            self._dirty = False
            self._pending = 0
            self._last_flush = time.monotonic()
            return True
        except Exception as e:
            logger.debug(f"保存发送限额状态失败: {e}")
            return False

    def _ensure_loaded(self):
        if self._times is None:
            self._times = self._read_file()
        return self._times

    @staticmethod
    def _prune(times, now=None):
        """只保留最近 24 小时，并保持有序。"""
        cutoff = (now or datetime.now()) - timedelta(hours=24)
        return sorted(t for t in times if t >= cutoff)

    def flush(self):
        """把内存里的待写计数落盘；没有改动时直接返回。"""
        with self._lock:
            if not self._dirty:
                return False
            return self._write_file(self._prune(self._ensure_loaded()))

    def load_send_times(self):
        with self._lock:
            return list(self._ensure_loaded())

    def save_send_times(self, times):
        with self._lock:
            self._times = list(times)
            self._dirty = True
            return self._write_file(self._prune(self._times))

    def file_quota(self):
        """返回今日/最近1小时的文件发送额度（本地统计，只统计本插件）

        限额配置为 0 时表示不限制，remaining 返回 None。
        """
        now = datetime.now()
        with self._lock:
            times = list(self._ensure_loaded())
        hour_ago = now - timedelta(hours=1)
        hour_count = sum(1 for t in times if t >= hour_ago)
        day_count = sum(1 for t in times if t.date() == now.date())
        return {
            "hour_count": hour_count,
            "hour_remaining": (
                None if self.settings.hourly_file_limit <= 0
                else max(0, self.settings.hourly_file_limit - hour_count)
            ),
            "day_count": day_count,
            "day_remaining": (
                None if self.settings.daily_file_limit <= 0
                else max(0, self.settings.daily_file_limit - day_count)
            ),
        }

    @staticmethod
    def quota_reached(quota):
        """任一限额已用完；None 表示该限额不限制"""
        return any(
            quota[key] is not None and quota[key] <= 0
            for key in ("hour_remaining", "day_remaining")
        )

    @staticmethod
    def quota_display(count, limit):
        return f"{count}/不限" if limit <= 0 else f"{count}/{limit}"

    @staticmethod
    def limit_text(limit):
        return "不限" if limit <= 0 else str(limit)

    def record_file_send(self, count=1):
        count = max(0, int(count))
        if not count:
            return
        now = datetime.now()
        with self._lock:
            self._ensure_loaded().extend([now] * count)
            self._dirty = True
            self._pending += count
            if (
                self._pending >= self.FLUSH_PENDING_COUNT
                or time.monotonic() - self._last_flush >= self.FLUSH_DEBOUNCE_SECONDS
            ):
                self._write_file(self._prune(self._times, now))

    def block_text(self, remaining_files=0):
        q = self.file_quota()
        if q["day_remaining"] is not None and q["day_remaining"] <= 0:
            return (
                f"⏳ 今日文件发送额度已用完（{q['day_count']}/{self.settings.daily_file_limit}）。\n"
                f"剩余 {remaining_files} 个文件未发送，请明天再试。\n"
                "已下载的图片会保留缓存，重新执行命令不会重新下载。"
            )
        if q["hour_remaining"] is not None and q["hour_remaining"] <= 0:
            return (
                f"⏳ 最近1小时文件发送额度已用完（{q['hour_count']}/{self.settings.hourly_file_limit}）。\n"
                f"剩余 {remaining_files} 个文件未发送，请至少等待约 1 小时后再试。\n"
                "已下载的图片会保留缓存，重新执行命令不会重新下载。"
            )
        return ""

    def status_text(self):
        q = self.file_quota()
        return (
            f"今日文件 {self.quota_display(q['day_count'], self.settings.daily_file_limit)}，"
            f"最近1小时 {self.quota_display(q['hour_count'], self.settings.hourly_file_limit)}"
        )

    # ========== asyncio 包装 ==========
    # 落盘虽已合并，仍可能在合并点做一次磁盘写，统一挪到线程里。
    async def file_quota_async(self):
        return await asyncio.to_thread(self.file_quota)

    async def record_file_send_async(self, count=1):
        await asyncio.to_thread(self.record_file_send, count)

    async def status_text_async(self):
        return await asyncio.to_thread(self.status_text)
