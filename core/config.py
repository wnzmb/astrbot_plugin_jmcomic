"""插件配置：把 AstrBotConfig 解析成只读的 PluginSettings，并构建 jmcomic option。"""

import inspect
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from astrbot.api import logger

from . import jmcompat
from .downloader import ADVANCED_RETRY_CONFIG


ORDER_MAP = {
    'mr': '最新',
    'mv': '最多浏览',
    'mp': '最多页数',
    'tf': '最多收藏',
    'tr': '评分最高',
    'md': '最多评论',
}


def _split_set(raw: Any) -> set[str]:
    """把逗号/中文逗号/空白分隔的配置串拆成集合。"""
    text = str(raw or "")
    text = (
        text.replace("，", ",").replace(" ", ",")
        .replace("\n", ",").replace("\t", ",")
    )
    return {item.strip() for item in text.split(",") if item.strip()}


def _parse_sensitive_map(raw: Any) -> dict[str, str]:
    """解析用户自定义敏感词：每行 `词=拼音`。"""
    result: dict[str, str] = {}
    for line in str(raw or "").strip().split("\n"):
        line = line.strip()
        if "=" not in line:
            continue
        word, pinyin = line.split("=", 1)
        word = word.strip()
        pinyin = pinyin.strip()
        if word and pinyin:
            result[word] = pinyin
    return result


def _build_option(
    *,
    client_type: str,
    custom_domains: list[str],
    username: str,
    password: str,
    photo_threads: int,
    image_threads: int,
    use_proxy: bool,
    proxy_url: str,
    request_timeout: int,
    client_retry_times: int,
    download_base_dir: Path,
):
    """按配置动态生成 jmcomic option。

    只写需要覆盖的字段：``JmOption.construct()`` 默认 ``cover_default=True``，
    会用 ``merge_default_dict`` 与上游默认配置做深度合并，因此没写的键
    （``client.async_impl``、``client.postman.type``、``plugins.valid`` 等）
    自动继承当前 jmcomic 版本的默认值。升级 jmcomic 时不必同步这些默认值。
    """
    # 每次构建都取当前代 jmcomic，AstrBot 重载依赖后不会用到旧模块对象。
    jm = jmcompat.module()
    if jm is None or not hasattr(jm, "JmOption"):
        raise RuntimeError("未找到可用的 jmcomic，请检查插件依赖是否安装")
    module_config = jmcompat.attr("JmModuleConfig")
    api_domain_list = getattr(module_config, "DOMAIN_API_LIST", []) or []

    # 用户显式配置 domain 时关闭上游自动更新。否则即使只使用自定义列表，
    # 当列表恰好等于内置 DOMAIN_API_LIST 时，update_old_api_domain() 仍会
    # 用自动更新列表覆盖（可能含返回空图片的坏节点）。
    if client_type == "api" and hasattr(
        module_config, "FLAG_API_CLIENT_AUTO_UPDATE_DOMAIN"
    ):
        module_config.FLAG_API_CLIENT_AUTO_UPDATE_DOMAIN = not bool(custom_domains)

    # 根据用户配置选择客户端类型：
    #   api  = API 客户端（移动端接口），功能全：收藏添加、评论翻页、签到、用户信息
    #   html = HTML 客户端（网页端接口），收藏/评论/签到受限；插件未提供分类浏览命令
    if client_type == "api":
        # 自定义域名优先，末尾追加内置静态域名作为兜底。上游自动更新已在上面
        # 关闭，因此不会再出现“集合等于默认列表就被覆盖”的问题。
        api_domains = list(custom_domains)
        for d in api_domain_list:
            if d not in api_domains:
                api_domains.append(d)
        domain_conf = {"api": api_domains}
    else:
        # HTML 域名未配置时交给 jmcomic 自动获取，避免在代码里硬编码
        domain_conf = {"html": custom_domains}

    # 明确覆盖系统代理：未启用时传空 dict，启用时 http/https 都走同一代理。
    proxy_map = {"http": proxy_url, "https": proxy_url} if use_proxy else {}

    option_dict = {
        # 上游默认 True，插件必须显式关闭，避免 jmcomic 往控制台打日志
        "log": False,
        "dir_rule": {
            # 目录保留 ID + 网站话数，标题写入 metadata.json，避免长标题
            # 触发 Windows MAX_PATH；结构：JM{漫画id}/P{章节id}_第N话/图片
            "rule": "Bd/JM{Aid}/P{Pid}_第{Palbum_index}话",
            "base_dir": str(download_base_dir),
            "normalize_zh": "zh-cn",
        },
        "download": {
            # 只覆盖用户可配的线程数与输出后缀；cache / image.decode 交给上游默认
            "threading": {
                "image": image_threads,
                "photo": photo_threads,
            },
            "image": {
                "suffix": ".jpg",
            },
        },
        "client": {
            "impl": client_type,
            "retry_times": client_retry_times,
            # 上游默认关闭客户端缓存，插件需要搜索/详情的磁盘缓存
            "cache": True,
            "domain": domain_conf,
            "postman": {
                "meta_data": {
                    "proxies": proxy_map,
                    "timeout": request_timeout,
                }
            },
        },
        "plugins": {
            "after_init": [],
        },
    }

    # 2.7.11 起登录态统一放在 option.auth：这里只放账号密码，真正的登录由
    # JmClientManager 首次使用时调用 login_with_option_auth() 完成，
    # 插件初始化阶段不再发起同步登录请求。
    # 2.7.10 及以前没有 auth 参数，继续用 login 插件保持兼容。
    supports_auth = "auth" in inspect.signature(jm.JmOption.__init__).parameters
    if supports_auth:
        option_dict["auth"] = (
            {"username": username, "password": password}
            if username and password
            else {}
        )

    # 请求级域名轮询：2.7.11 及以前由 advanced_retry 插件提供；
    # 2.7.12 起客户端已内置“主站 + 图床”的失败计数与域名切换，再注入只会
    # 触发一条 deprecated 提示，因此按版本跳过。
    if not jmcompat.version_at_least("2.7.12"):
        option_dict["plugins"]["after_init"].append({
            "plugin": "advanced_retry",
            "kwargs": {
                "retry_config": dict(ADVANCED_RETRY_CONFIG)
            }
        })

    if not supports_auth and username and password:
        option_dict["plugins"]["after_init"].append({
            "plugin": "login",
            "kwargs": {
                "username": username,
                "password": password,
            }
        })

    # 直接构造：construct 内部会与上游默认配置深度合并，
    # 省掉 yaml.dump → create_option_by_str 的序列化往返。
    option = jm.JmOption.construct(option_dict)
    return option


@dataclass(frozen=True)
class PluginSettings:
    """初始化后只读的插件配置快照。"""

    plugin_dir: Path
    data_dir: Path
    download_base_dir: Path
    zip_base_dir: Path
    send_state_file: Path
    history_file: Path
    checkin_file: Path
    subscription_file: Path

    username: str
    password: str
    custom_domains: list[str]
    photo_threads: int
    image_threads: int
    request_timeout: int
    client_retry_times: int
    download_retry_times: int
    download_retry_interval: float
    login_ttl_minutes: int
    domain_auto_refresh: bool
    domain_refresh_interval: int
    per_page: int
    allow_group: bool
    enabled_groups: set[str]
    numeric_search_as_album: bool
    subscribe_interval: int
    subscription_push_limit: int
    convert_enabled: bool
    convert_title: bool
    convert_tags: bool
    convert_author: bool
    convert_comment: bool
    sensitive_filter: bool
    output_image: bool
    output_image_font: str
    tease_enabled: bool
    cache_days: int
    comment_count: int
    history_max: int
    dual_search: bool

    owner_ids: set[str]
    daily_file_limit: int
    hourly_file_limit: int
    max_batch_targets: int
    send_cover: bool
    send_interval: float
    zip_group_size: int
    pdf_page_limit: int
    zip_page_limit: int
    include_info_page: bool
    page_turn_timeout: int
    page_turn_keyword_enabled: bool
    page_prefetch_pages: int
    confirm_timeout: int

    use_proxy: bool
    proxy_url: str
    client_type: str
    custom_sensitive_map: dict[str, str] = field(default_factory=dict)

    option: Any = None
    order_map: dict[str, str] = field(default_factory=lambda: dict(ORDER_MAP))

    @classmethod
    def from_config(cls, config: Any, plugin_dir: Path) -> "PluginSettings":
        """从 AstrBot 配置解析设置。

        plugin_dir 必须由调用方（main.py）传入插件根目录，不能用本文件的
        __file__ 推算，否则 data_dir 会算错两级。
        """
        config = config or {}
        plugin_dir = Path(plugin_dir)

        # 路径配置：放到 plugin_data 下，插件更新不会丢
        # 插件目录: .../data/plugins/astrbot_plugin_jmcomic/
        # 往上两级到 data/，再进 plugin_data/astrbot_plugin_jmcomic/
        data_dir = plugin_dir.parent.parent / "plugin_data" / "astrbot_plugin_jmcomic"
        # storage_dir 只覆盖下载图片与 ZIP 的输出根目录；history/subscriptions
        # 等状态文件仍留在 data_dir，避免用户换盘后状态文件跟着丢。
        storage_dir_raw = str(config.get("storage_dir", "") or "").strip()
        if storage_dir_raw:
            storage_root = Path(storage_dir_raw).expanduser()
            if not storage_root.is_absolute():
                # 相对路径按默认 plugin_data 目录解析，不依赖进程 cwd
                storage_root = (data_dir / storage_root).resolve()
        else:
            storage_root = data_dir
        download_base_dir = storage_root / "downloads"
        zip_base_dir = storage_root / "zips"

        username = config.get("username", "")
        password = config.get("password", "")
        domain_str = config.get("domain", "")
        # 支持多个域名，逗号分隔
        custom_domains = [d.strip() for d in domain_str.split(",") if d.strip()]
        photo_threads = int(config.get("photo_threads", 2))
        image_threads = int(config.get("image_threads", 5))
        request_timeout = min(60, max(5, int(config.get("request_timeout", 15) or 15)))
        client_retry_times = min(
            10, max(1, int(config.get("client_retry_times", 5) or 5))
        )
        download_retry_times = min(
            10, max(1, int(config.get("download_retry_times", 3) or 3))
        )
        download_retry_interval = min(
            30.0,
            max(0.0, float(config.get("download_retry_interval", 3.0) or 0.0)),
        )
        login_ttl_minutes = min(
            120, max(1, int(config.get("login_ttl_minutes", 10) or 10))
        )
        # 定时域名刷新：默认关闭，打开后才挂后台任务；最小间隔 30 分钟
        domain_auto_refresh = bool(config.get("domain_auto_refresh", False))
        domain_refresh_interval = min(
            86400,
            max(
                1800,
                int(config.get("domain_refresh_interval", 21600) or 21600),
            ),
        )
        max_batch_targets = min(
            50, max(0, int(config.get("max_batch_targets", 0) or 0))
        )
        send_cover = bool(config.get("send_cover", True))
        confirm_timeout = min(
            120, max(5, int(config.get("confirm_timeout", 30) or 30))
        )
        subscription_push_limit = min(
            30, max(1, int(config.get("subscription_push_limit", 10) or 10))
        )
        page_turn_keyword_enabled = bool(
            config.get("page_turn_keyword_enabled", True)
        )
        include_info_page = bool(config.get("include_info_page", True))

        # 客户端类型：api（默认，功能全）或 html（支持分类筛选）
        client_type = config.get("client_type", "api").lower()
        if client_type not in ("api", "html"):
            client_type = "api"

        # 代理：use_proxy=false 时显式传空 dict，避免系统代理环境变量干扰
        proxy_url = str(config.get("proxy_url", "") or "").strip()
        use_proxy = bool(config.get("use_proxy", False)) and bool(proxy_url)
        if bool(config.get("use_proxy", False)) and not proxy_url:
            logger.warning("已开启 use_proxy，但 proxy_url 为空，本次按直连处理")

        # ZIP 按章数合并；PDF 按页数合并，两者互不影响。
        # 旧配置 pdf_group_size 仅作为 ZIP 合并章数的兼容回退。
        configured_group = int(
            config.get("zip_group_size", config.get("pdf_group_size", 5)) or 0
        )
        configured_pages = int(config.get("pdf_page_limit", 100) or 0)
        # ZIP 单章页数上限，0 表示不按页数切分，只按章数合并
        configured_zip_pages = int(config.get("zip_page_limit", 200) or 0)

        option = _build_option(
            client_type=client_type,
            custom_domains=custom_domains,
            username=username,
            password=password,
            photo_threads=photo_threads,
            image_threads=image_threads,
            use_proxy=use_proxy,
            proxy_url=proxy_url,
            request_timeout=request_timeout,
            client_retry_times=client_retry_times,
            download_base_dir=download_base_dir,
        )

        return cls(
            plugin_dir=plugin_dir,
            data_dir=data_dir,
            download_base_dir=download_base_dir,
            zip_base_dir=zip_base_dir,
            send_state_file=data_dir / "send_limits.json",
            history_file=data_dir / "history.json",
            checkin_file=data_dir / "checkin_state.json",
            subscription_file=data_dir / "subscriptions.json",
            username=username,
            password=password,
            custom_domains=custom_domains,
            photo_threads=photo_threads,
            image_threads=image_threads,
            request_timeout=request_timeout,
            client_retry_times=client_retry_times,
            download_retry_times=download_retry_times,
            download_retry_interval=download_retry_interval,
            login_ttl_minutes=login_ttl_minutes,
            domain_auto_refresh=domain_auto_refresh,
            domain_refresh_interval=domain_refresh_interval,
            per_page=int(config.get("per_page", 10)),
            allow_group=config.get("allow_group", True),
            # 群白名单：逗号分隔的群号；为空时沿用 allow_group 的全局开关
            enabled_groups=_split_set(config.get("enabled_groups", "")),
            numeric_search_as_album=bool(config.get("numeric_search_as_album", False)),
            # 订阅更新检查间隔（秒），0 表示关闭后台检查；命令仍可正常增删订阅
            subscribe_interval=max(0, int(config.get("subscribe_interval", 3600) or 0)),
            subscription_push_limit=subscription_push_limit,
            convert_enabled=config.get("convert_enabled", True),
            convert_title=config.get("convert_title", True),
            convert_tags=config.get("convert_tags", True),
            convert_author=config.get("convert_author", True),
            convert_comment=config.get("convert_comment", True),
            sensitive_filter=config.get("sensitive_filter", True),
            output_image=bool(config.get("output_image", False)),
            output_image_font=str(
                config.get("output_image_font", "") or ""
            ).strip(),
            tease_enabled=config.get("tease_enabled", False),
            cache_days=int(config.get("cache_days", 7)),
            comment_count=int(config.get("comment_count", 10)),
            history_max=max(0, int(config.get("history_max", 200) or 0)),
            dual_search=config.get("dual_search", True),
            # 号主与文件发送限额（方案B：账号类命令只允许号主）
            owner_ids=_split_set(config.get("owner_ids", "")),
            daily_file_limit=max(0, int(config.get("daily_file_limit", 0) or 0)),
            hourly_file_limit=max(0, int(config.get("hourly_file_limit", 0) or 0)),
            max_batch_targets=max_batch_targets,
            send_cover=send_cover,
            send_interval=max(0.0, float(config.get("send_interval", 5.0))),
            zip_group_size=min(50, max(1, configured_group or 5)),
            pdf_page_limit=min(500, max(1, configured_pages or 100)),
            zip_page_limit=min(500, max(0, configured_zip_pages)),
            include_info_page=include_info_page,
            # 翻页会话有效期：发送“下一页/下页”或 /jmnext 时使用
            page_turn_timeout=max(0, int(config.get("page_turn_timeout", 60) or 0)),
            page_turn_keyword_enabled=page_turn_keyword_enabled,
            # 后台预取页数：jmv/jmlist 当前页之后预取 N 页话页数，0=关闭
            page_prefetch_pages=min(
                5, max(0, int(config.get("page_prefetch_pages", 2) or 0))
            ),
            confirm_timeout=confirm_timeout,
            use_proxy=use_proxy,
            proxy_url=proxy_url,
            client_type=client_type,
            custom_sensitive_map=_parse_sensitive_map(config.get("custom_sensitive", "")),
            option=option,
        )

    def refresh_option(self):
        """用当前代 jmcomic 重建 option。

        AstrBot 桌面版重载插件依赖后，旧的 option 绑定的是旧“代”的
        jmcomic 类，继续使用会出现跨代类不匹配（BUG-027），因此需要重建。

        PluginSettings 是 frozen dataclass，直接 ``self.option = ...`` 会抛
        FrozenInstanceError（且被 client 的 try/except 吞掉，导致 option
        实际从未重建）。这里只对运行期依赖句柄做一次定向写入，其余字段
        仍保持只读。
        """
        option = _build_option(
            client_type=self.client_type,
            custom_domains=self.custom_domains,
            username=self.username,
            password=self.password,
            photo_threads=self.photo_threads,
            image_threads=self.image_threads,
            use_proxy=self.use_proxy,
            proxy_url=self.proxy_url,
            request_timeout=self.request_timeout,
            client_retry_times=self.client_retry_times,
            download_base_dir=self.download_base_dir,
        )
        object.__setattr__(self, "option", option)
        return option

    def prepare_directories(self) -> None:
        """创建数据目录、清理过期缓存、初始化状态文件。"""
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.download_base_dir.mkdir(parents=True, exist_ok=True)
        self.zip_base_dir.mkdir(parents=True, exist_ok=True)
        self._cleanup_expired_cache()
        for path in (self.history_file, self.subscription_file):
            if not path.exists():
                path.write_text("{}", encoding="utf-8")

    def _cleanup_expired_cache(self) -> None:
        """启动时自动清理过期缓存"""
        if self.cache_days <= 0:
            return
        now = time.time()
        for item in self.download_base_dir.iterdir():
            if item.is_dir() and not item.name.startswith('.'):
                mtime = item.stat().st_mtime
                if now - mtime > self.cache_days * 86400:
                    shutil.rmtree(item, ignore_errors=True)
                    logger.info(f"自动清理过期缓存: {item.name}")

    def zip_page_hint(self) -> str:
        if self.zip_page_limit <= 0:
            return "页数不限"
        return f"每册不超过 {self.zip_page_limit} 页"
