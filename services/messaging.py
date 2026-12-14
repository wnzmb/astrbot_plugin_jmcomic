"""统一消息输出：敏感词/繁简转换、QQ 官方消息预算、日志违规检测。

这是唯一直接调用 event.plain_result / event.chain_result 的层。
"""

from pathlib import Path

import astrbot.api.message_components as Comp

from .text_image import TextImageRenderer


# 账号类命令不经过全局敏感词转换，避免把用户 ID/账号信息误处理。
# jmfav 不在其中：收藏标题属于内容，必须走敏感词替换。
ACCOUNT_COMMANDS = {"jmcheckin", "jmme", "jmwhoami"}

# 内容型命令：开启图片模式后，较长结果渲染为图片；短状态仍走文本
IMAGE_COMMANDS = {
    "jms", "jma", "jmt", "jmr", "jmw",
    "jmv", "jmlist", "jmc", "jmrank", "jmhis",
    "jmfav", "jmsub",
}
TEXT_PREFIXES = (
    "⚠️", "⚠", "❌", "ℹ️", "ℹ", "💡", "⏹️", "📊",
    "用法：", "当前",
)


class MessagingService:
    def __init__(self, settings, text, renderer=None):
        self.settings = settings
        self.text = text
        self.renderer = renderer or TextImageRenderer(settings)

    def command_name(self, event):
        try:
            first = (getattr(event, "message_str", "") or "").strip().split()[0]
            return first[1:] if first.startswith("/") else first
        except Exception:
            return ""

    def image_enabled(self):
        return bool(getattr(self.settings, "output_image", False))

    @staticmethod
    def _subcommand(event):
        try:
            parts = (getattr(event, "message_str", "") or "").split()
            return parts[1].lower() if len(parts) > 1 else ""
        except Exception:
            return ""

    def _force_text(self, event, command):
        """写操作/短确认不转图，保持文本反馈。"""
        sub = self._subcommand(event)
        if command == "jmfav":
            # 纯 jmfav 只列文件夹；mk/rename/rm/mv/export 仍走文本
            if not sub:
                return True
            return sub in {
                "mk", "new", "create", "rename", "ren",
                "rm", "mv", "move", "export",
            }
        return False

    def _force_image(self, event, command):
        """用户指定的写操作成功回执也转图（错误/用法仍文本）。"""
        if not self.image_enabled() or command not in IMAGE_COMMANDS:
            return False
        sub = self._subcommand(event)
        if command == "jmfav":
            return sub in {"add", "del"}
        if command == "jmsub":
            # <id> / del / list；无参数和 add 仍走用法文本
            return sub not in {"", "add"}
        return False

    def _looks_like_prompt(self, text):
        """错误/用法/确认/状态类提示一律文本，便于复制与排查。"""
        stripped = str(text or "").lstrip()
        if not stripped:
            return False
        if stripped.startswith(TEXT_PREFIXES):
            return True
        return "用法：" in stripped[:120]

    def _info_carries_content(self, event, command, text):
        """`jmfav add/del` 的 `ℹ️` 回执后面拼着整段收藏列表，属内容结果。

        同一条命令第一次是 `✅ 已收藏`（图片），第二次是 `ℹ️ 已经在收藏夹里`
        （原本是文本），形态不一致；这里让带列表的 `ℹ️` 也走图片。
        单行 `ℹ️` 提示（如 `jmsub del` 未订阅）仍保持文本。
        """
        if command != "jmfav":
            return False
        if self._subcommand(event) not in {"add", "del"}:
            return False
        stripped = str(text or "").lstrip()
        return stripped.startswith(("ℹ️", "ℹ")) and "\n" in str(text or "")

    def _prompt_blocks_image(self, event, command, text):
        if not self._looks_like_prompt(text):
            return False
        return not self._info_carries_content(event, command, text)

    def should_render_image(self, command, text):
        if not self.image_enabled() or not text:
            return False
        if str(command or "") not in IMAGE_COMMANDS:
            return False
        # 只按“多行”判定：单行进度/状态（哪怕关键词很长）始终走文本
        return "\n" in str(text)

    def _image_components(self, text):
        """把文本渲染成图片组件；失败返回 None。"""
        try:
            display = self.text.safe_text(text)
            images = self.renderer.render(display)
        except Exception:
            return None
        if not images:
            return None
        return [Comp.Image.fromBytes(png) for png in images]

    def build_chain(self, command, text, force_text=False):
        """给直发路径用：返回 MessageChain 的组件列表（Plain 或 Image）。"""
        text = "" if text is None else str(text)
        if (
            not force_text
            and not self._looks_like_prompt(text)
            and self.should_render_image(command, text)
        ):
            components = self._image_components(text)
            if components:
                return components
        safe = self.text.safe_text(text)
        if command not in ACCOUNT_COMMANDS:
            safe = self.text.mask_sensitive(safe)
        return [Comp.Plain(safe)]

    def output_text(self, event, text):
        """所有非账号类输出统一做繁简/敏感词处理"""
        if self.command_name(event) in ACCOUNT_COMMANDS:
            return text
        # 图片模式下 safe_text 只做繁简转换，文本路径必须补做敏感词替换
        return self.text.mask_sensitive(self.text.safe_text(text))

    def plain(self, event, text):
        command = self.command_name(event)
        if (
            not self._force_text(event, command)
            and not self._prompt_blocks_image(event, command, text)
            and (
                self._force_image(event, command)
                or self.should_render_image(command, text)
            )
        ):
            components = self._image_components(text)
            if components:
                return event.chain_result(components)
        return event.plain_result(self.output_text(event, text))

    def chain(self, event, chain):
        """处理 chain 中的文本组件，文件/图片组件保持原样"""
        if self.command_name(event) in ACCOUNT_COMMANDS:
            return event.chain_result(chain)
        safe_chain = []
        for component in chain:
            if isinstance(component, Comp.Plain):
                safe_chain.append(Comp.Plain(self.output_text(event, getattr(component, "text", ""))))
            else:
                safe_chain.append(component)
        return event.chain_result(safe_chain)

    @staticmethod
    def is_qq_official(event):
        try:
            return event.get_platform_name() == "qq_official"
        except Exception:
            return False

    def message_budget(self, event):
        """QQ 官方单聊 4 条、群聊 5 条；其他平台不限制。"""
        if not self.is_qq_official(event):
            return None
        try:
            return 5 if str(event.get_group_id() or "") else 4
        except Exception:
            return 4

    # ========== QQ 消息违规检测 ==========
    def backend_log_path(self):
        """定位 AstrBot 的 backend.log，用于检测平台静默拦截"""
        candidates = []
        try:
            # .../.astrbot/data/plugin_data/<plugin> -> .../.astrbot/logs/backend.log
            candidates.append(self.settings.data_dir.parents[2] / "logs" / "backend.log")
            candidates.append(self.settings.data_dir.parents[1] / "logs" / "backend.log")
        except Exception:
            pass
        candidates.append(Path("logs") / "backend.log")
        for path in candidates:
            try:
                if path.exists():
                    return path
            except Exception:
                continue
        return None

    def log_pos(self):
        path = self.backend_log_path()
        if path is None:
            return 0
        try:
            return path.stat().st_size
        except Exception:
            return 0

    def log_has_violation(self, offset):
        """从 offset 开始读日志，检测“消息内容违规”类错误"""
        path = self.backend_log_path()
        if path is None:
            return False
        try:
            size = path.stat().st_size
            if offset <= 0 or offset > size:
                offset = max(0, size - 65536)
            with path.open("r", encoding="utf-8", errors="ignore") as f:
                f.seek(offset)
                text = f.read()
        except Exception:
            return False
        return any(k in text for k in ("消息内容违规", "内容违规", "40034006"))

    @staticmethod
    def is_violation_error(err):
        """递归检查发送异常及 tenacity 重试原因里是否包含违规关键词"""
        texts = []
        cur = err
        for _ in range(6):
            if cur is None:
                break
            try:
                texts.append(str(cur))
            except Exception:
                pass
            last_attempt = getattr(cur, "last_attempt", None)
            if last_attempt is not None:
                try:
                    texts.append(str(last_attempt.exception()))
                except Exception:
                    pass
            cur = getattr(cur, "__cause__", None) or getattr(cur, "__context__", None)
        text = " ".join(texts)
        return any(k in text for k in ("消息内容违规", "内容违规", "40034006"))
