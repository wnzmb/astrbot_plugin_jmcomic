"""jmcomic 客户端管理：登录态缓存与异常翻译。"""

import asyncio
import threading
import time
from urllib.parse import urlsplit

from astrbot.api import logger

from . import jmcompat


class JmClientManager:
    """单实例缓存已登录客户端，避免每个命令都重新登录。"""

    # 登录态不是永久的：实测 14:58 登录后，15:28 收藏夹接口已返回 401。
    # 默认缓存 10 分钟就重新 login，可由 login_ttl_minutes 调整；
    # 仍在有效期内的命令不会重复登录。
    DEFAULT_LOGIN_TTL_MINUTES = 10

    def __init__(self, settings):
        self.settings = settings
        self.login_ttl_seconds = max(
            1,
            int(
                getattr(
                    settings,
                    "login_ttl_minutes",
                    self.DEFAULT_LOGIN_TTL_MINUTES,
                )
                or self.DEFAULT_LOGIN_TTL_MINUTES
            ),
        ) * 60
        self._cached_client = None
        self._cached_at = 0.0
        # 记录创建客户端时的 jmcomic 代际，用于识别 AstrBot 重载依赖
        self._jm_generation = jmcompat.generation()
        # 订阅检查会通过 asyncio.to_thread(get_client) 在线程里登录，
        # 命令协程可能同时调用 get_client；用线程锁覆盖“检查缓存 + 登录”。
        self._client_lock = threading.RLock()
        # 空 page_arr 节点轮换：首次失败时记录实际域名列表，之后按顺序切换
        self._domain_candidates: list[str] = []
        self._domain_cursor = -1

    def _sync_generation(self):
        """jmcomic 模块被重载后，重建 option 与客户端。

        AstrBot 桌面版会把 jmcomic 从 sys.modules 弹出并从 data/site-packages
        重新执行；旧客户端仍指向旧“代”的类，而库内部延迟导入会拿到新“代”，
        导致 `不支持的类型: JmAlbumDetail` 这类跨代错误（BUG-027）。
        """
        generation = jmcompat.generation()
        if generation == self._jm_generation:
            return
        self._jm_generation = generation
        self._cached_client = None
        self._cached_at = 0.0
        try:
            self.settings.refresh_option()
        except Exception as e:
            logger.warning(f"jmcomic 重载后重建 option 失败，继续使用旧配置: {e}")
        # 换代后域名列表可能来自新的上游配置，重新探测
        self._domain_candidates = []
        self._domain_cursor = -1
        logger.info("检测到 jmcomic 模块被重载，已重建客户端")

    def _login(self, client):
        """登录，并把登录态写回 option.auth，返回可用的客户端。

        2.7.11 起 ``client.login()`` 只作用于当前实例，不再修改全局 option；
        而下载器会用 option 新建客户端。因此有 ``login_with_option_auth`` 时
        优先走它（cookies/user_id 会写回 auth），再从 option 重建客户端，
        避免长时间运行后新客户端仍带初始化阶段的旧 cookies。

        登录成功后把缓存客户端固定到实际登录域名：2.7.15 起收藏夹等接口
        在多域名客户端上可能命中不认当前会话的节点，返回「請先登入會員」。
        """
        username = self.settings.username
        password = self.settings.password
        if not (username and password):
            self._cached_at = time.monotonic()
            return client

        option = self.settings.option
        refresh_auth = getattr(option, "login_with_option_auth", None)
        auth = getattr(option, "auth", None)
        if callable(refresh_auth) and auth is not None:
            try:
                store = auth.src_dict if hasattr(auth, "src_dict") else auth
                store["username"] = username
                store["password"] = password
                login_resp = refresh_auth(force=True)
                client = option.new_jm_client()
                self._pin_client_to_login_domain(client, login_resp)
                logger.info("JMComic 客户端登录成功（登录态已写回 option.auth）")
            except Exception as e:
                raise Exception(f"登录失败，请检查账号密码或镜像域名配置：{e}")
        else:
            try:
                login_resp = client.login(username, password)
                self._pin_client_to_login_domain(client, login_resp)
                logger.info("JMComic 客户端登录成功")
            except Exception as e:
                raise Exception(f"登录失败，请检查账号密码或镜像域名配置：{e}")
        self._cached_at = time.monotonic()
        return client

    @staticmethod
    def _login_domain(login_resp):
        """从登录响应 URL 提取实际登录域名。"""
        url = getattr(login_resp, "url", "") or ""
        try:
            return urlsplit(str(url)).hostname or ""
        except Exception:
            return ""

    @classmethod
    def _pin_client_to_login_domain(cls, client, login_resp):
        """把已登录客户端固定到登录域名，避免多域名会话串台。"""
        domain = cls._login_domain(login_resp)
        if not domain or not hasattr(client, "set_domain_list"):
            return
        try:
            client.set_domain_list([domain])
        except Exception as e:
            logger.debug(f"固定登录域名失败（继续使用原域名列表）: {e}")

    def get_client(self):
        """创建客户端；若配置了账号密码则登录，登录态过期后自动重登。

        签到、收藏夹、搜索等接口需要登录态；下载器则用 option 新建客户端，
        所以登录必须写回 option.auth（见 ``_login``），否则新客户端拿不到
        cookies 与 user_id。

        注意：本方法可能执行同步登录网络请求，协程里请用
        ``get_client_async()``，否则会阻塞事件循环。
        """
        # 优先返回仍在有效期内的已登录客户端
        with self._client_lock:
            self._sync_generation()
            if (
                self._cached_client is not None
                and time.monotonic() - self._cached_at < self.login_ttl_seconds
            ):
                return self._cached_client

            if self._cached_client is None:
                self._cached_client = self.settings.option.new_jm_client()
            self._cached_client = self._login(self._cached_client)
            return self._cached_client

    async def get_client_async(self):
        """异步版 ``get_client()``：把可能包含登录网络请求的调用挪出事件循环。"""
        return await asyncio.to_thread(self.get_client)

    async def call_with_auth_retry(self, method_name, *args, **kwargs):
        """调用客户端方法；登录失败时刷新登录态/切换域名后重试。

        用于收藏夹等对登录态敏感的只读接口。2.7.15 起多域名客户端可能命中
        不认当前 cookies 的节点并抛 AuthExpiredException；单纯重登不一定够，
        因此第二次失败后再做一次域名轮换。
        """
        client = await self.get_client_async()
        last_exc = None
        for attempt in range(3):
            try:
                method = getattr(client, method_name)
                return await asyncio.to_thread(method, *args, **kwargs)
            except Exception as e:
                last_exc = e
                if not self.is_auth_error(e):
                    raise
                if attempt == 0:
                    client = await asyncio.to_thread(self.refresh_client)
                elif self.failover_domain():
                    client = await asyncio.to_thread(self.refresh_client)
                else:
                    raise
        raise last_exc

    def _domain_key(self):
        """当前客户端类型对应的 domain 配置键。"""
        client_type = str(getattr(self.settings, "client_type", "api") or "api")
        return "html" if client_type.lower() == "html" else "api"

    def _current_domains(self):
        """从 option.client.domain 里取当前类型的域名列表。"""
        option = getattr(self.settings, "option", None)
        client_conf = getattr(option, "client", None)
        domain_conf = getattr(client_conf, "domain", None)
        if hasattr(domain_conf, "src_dict"):
            domain_conf = domain_conf.src_dict
        if isinstance(domain_conf, dict):
            domain_conf = domain_conf.get(self._domain_key(), [])
        if isinstance(domain_conf, str):
            return [domain_conf] if domain_conf else []
        try:
            return [str(d) for d in (domain_conf or []) if d]
        except TypeError:
            return []

    def _ensure_domain_candidates(self):
        """首次轮换时记录候选域名顺序。

        优先使用 option.client.domain（用户自定义 + 内置静态列表），再合并
        当前 client 实际域名。登录后缓存 client 会被固定到登录域名，不能只
        看 client.get_domain_list()，否则会丢失下载/故障切换的完整候选。
        """
        if self._domain_candidates:
            return
        candidates = list(self._current_domains())
        try:
            client = self.get_client()
            for domain in client.get_domain_list():
                domain = str(domain or "")
                if domain and domain not in candidates:
                    candidates.append(domain)
        except Exception as e:
            logger.warning(f"获取当前域名列表失败，改用配置域名: {e}")
        self._domain_candidates = list(dict.fromkeys(candidates))
        self._domain_cursor = 0 if self._domain_candidates else -1

    def _clear_option_cache(self, option):
        """清理上游以 option 为 key 的 album/photo 缓存。"""
        registry = jmcompat.attr(
            "CacheRegistry", module_name="jmcomic.jm_option"
        )
        if registry is None:
            registry = jmcompat.attr("CacheRegistry")
        if registry is not None and hasattr(registry, "REGISTRY"):
            registry.REGISTRY.pop(option, None)

    def failover_domain(self):
        """当前域名返回空图片时，切到下一个候选域名。

        返回 True 表示已切换并重建缓存客户端；False 表示没有更多候选。
        调用方通常在下一次下载尝试前重新 ``get_client()``。
        """
        with self._client_lock:
            self._sync_generation()
            self._ensure_domain_candidates()
            if len(self._domain_candidates) < 2:
                return False
            next_cursor = self._domain_cursor + 1
            option = self.settings.option
            if next_cursor >= len(self._domain_candidates):
                # 本轮候选耗尽：恢复完整列表，供下一条命令重新尝试
                self._domain_cursor = -1
                option.client.domain = {
                    self._domain_key(): list(self._domain_candidates)
                }
                self._cached_client = None
                self._cached_at = 0.0
                self._clear_option_cache(option)
                return False

            self._domain_cursor = next_cursor
            # 保留剩余候选，避免把 option 永久收窄成单域名
            remaining = self._domain_candidates[next_cursor:]
            option.client.domain = {self._domain_key(): remaining}
            self._cached_client = None
            self._cached_at = 0.0
            # 上游 CacheRegistry 以 option 为 key 缓存 album/photo；换域名后必须
            # 清掉，否则 check_photo 会复用坏节点写下的 page_arr=[]，继续 0 图。
            self._clear_option_cache(option)
            logger.warning(
                f"当前域名未返回图片，切换域名重试: {remaining[0] if remaining else ''}"
            )
            return True

    def refresh_client(self):
        """登录态被服务端判定失效时，丢弃缓存并重新登录。"""
        with self._client_lock:
            self._cached_client = None
            self._cached_at = 0.0
            return self.get_client()

    def current_option(self):
        """返回当前代 jmcomic 的 option；模块被重载后自动重建。"""
        with self._client_lock:
            self._sync_generation()
            return self.settings.option

    @staticmethod
    def is_auth_error(error):
        """判断异常是否属于登录态失效（401 / 請先登入會員）。"""
        text = str(error)
        return any(
            keyword in text
            for keyword in ("401", "請先登入", "请先登入", "未登入", "未登录")
        )

    def invalidate(self):
        """客户端登录态失效时调用，下次请求会重新登录"""
        with self._client_lock:
            self._cached_client = None
            self._cached_at = 0.0

    def configured_username(self):
        """返回配置里的登录用户名：优先 option.auth（2.7.11+），兼容旧版 login 插件。"""
        option = getattr(self.settings, "option", None)
        auth = getattr(option, "auth", None)
        if auth is not None:
            try:
                name = auth.get("username") if hasattr(auth, "get") else None
            except Exception:
                name = None
            if name:
                return str(name)
        try:
            for plugin in option.plugins.after_init:
                if plugin.get('plugin') == 'login':
                    return plugin.get('kwargs', {}).get('username', '') or ''
        except Exception:
            pass
        return ''

    def handle_exception(self, e: Exception, action: str = "操作") -> str:
        """把 jmcomic 异常转换为用户友好的提示"""
        if jmcompat.is_exception(e, "MissingAlbumPhotoException"):
            return "❌ 查无此本/话，请检查 ID 是否正确"
        elif jmcompat.is_exception(e, "RequestRetryAllFailException"):
            return (
                "❌ 网络请求全部失败，可尝试在插件配置中更换域名；"
                "如已启用代理，请检查 proxy_url 是否可连通\n"
                f"{e}"
            )
        elif jmcompat.is_exception(e, "PartialDownloadFailedException"):
            return "⚠️ 部分图片下载失败，已下载图片会保留缓存，请稍后重试"
        elif jmcompat.is_exception(e, "DownloadCancelledException"):
            return "⏹️ 下载已取消"
        else:
            logger.error(f"{action}失败: {e}", exc_info=True)
            return f"❌ {action}失败：{e}"
