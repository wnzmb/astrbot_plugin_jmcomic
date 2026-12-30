"""jmcomic 上游契约测试：升级 jmcomic 后先跑这个文件。

只断言插件真正依赖的接口、字段与语义，不访问网络。
任何一条失败，都说明升级会波及插件，必须同步改造后再发版。
"""

import inspect
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent))

import jmcomic  # noqa: E402

from astrbot_plugin_jmcomic.core import jmcompat  # noqa: E402


def _params(func):
    return inspect.signature(func).parameters


class UpstreamContractTest(unittest.TestCase):
    # ---------- 详情接口（v0.7.11 allow_redirect 兼容依赖） ----------
    def test_album_detail_accepts_allow_redirect(self):
        for cls in (jmcomic.JmApiClient, jmcomic.JmHtmlClient):
            self.assertIn(
                "allow_redirect",
                _params(cls.get_album_detail),
                f"{cls.__name__}.get_album_detail 缺少 allow_redirect",
            )

    def test_photo_detail_signature(self):
        for cls in (jmcomic.JmApiClient, jmcomic.JmHtmlClient):
            params = _params(cls.get_photo_detail)
            self.assertIn("fetch_album", params, cls.__name__)
            self.assertIn("fetch_scramble_id", params, cls.__name__)

    def test_album_entity_fields(self):
        params = _params(jmcomic.JmAlbumDetail.__init__)
        for name in ("series_id", "is_favorite", "liked", "page_count"):
            self.assertIn(name, params, f"JmAlbumDetail 缺少字段 {name}")

    # ---------- 下载与取消（v0.7.11 DownloadControl 依赖） ----------
    def test_download_async_accepts_control(self):
        for func in (jmcomic.download_album_async, jmcomic.download_photo_async):
            self.assertIn("control", _params(func), func.__name__)

    def test_download_control_api(self):
        control = jmcomic.DownloadControl()
        self.assertFalse(control.is_cancelled)
        self.assertTrue(control.cancel("contract"))
        self.assertTrue(control.is_cancelled)

    def test_cancelled_exception_exists(self):
        self.assertTrue(issubclass(jmcomic.DownloadCancelledException, BaseException))

    def test_async_downloader_hooks(self):
        for name in (
            "before_album",
            "before_photo",
            "before_image",
            "after_image",
            "after_album",
        ):
            self.assertTrue(
                hasattr(jmcomic.JmAsyncDownloader, name),
                f"JmAsyncDownloader 缺少钩子 {name}",
            )

    # ---------- 客户端内部细节（签到兼容路径依赖） ----------
    def test_api_client_checkin_internals(self):
        for name in ("req_api", "API_DAILY_CHK", "DAILY_ALREADY_CHECKED_IN_KEYWORDS"):
            self.assertTrue(
                hasattr(jmcomic.JmApiClient, name),
                f"JmApiClient 缺少 {name}，签到兼容路径会失效",
            )

    def test_daily_checkin_resp_codes(self):
        self.assertEqual(jmcomic.JmDailyCheckinResp.CODE_SUCCESS, 0)
        self.assertEqual(jmcomic.JmDailyCheckinResp.CODE_ALREADY_CHECKED_IN, 1)

    def test_crypto_tool_decode(self):
        self.assertTrue(callable(jmcomic.JmCryptoTool.decode_resp_data))

    # ---------- 配置构造（v0.7.13 默认值合并依赖） ----------
    def test_option_construct_merges_defaults(self):
        option = jmcomic.JmOption.construct({"client": {"retry_times": 2}})
        # 显式覆盖生效
        self.assertEqual(option.client.retry_times, 2)
        # 未写的键由默认配置补齐（深度合并）
        self.assertTrue(hasattr(option, "dir_rule"))
        self.assertTrue(option.download.src_dict.get("cache") is True)

    def test_module_config_domains(self):
        module_config = jmcomic.JmModuleConfig
        self.assertIsInstance(module_config.DOMAIN_API_LIST, list)
        self.assertTrue(
            hasattr(module_config, "DOMAIN_HTML_LIST")
            or hasattr(module_config, "DOMAIN_HTML")
        )
        self.assertTrue(hasattr(module_config, "DOMAIN_API_UPDATED_LIST"))

        if jmcompat.version_at_least("2.7.12"):
            # 2.7.12 移除 DOMAIN_HTML 与旧域名查询方法，插件不能直接访问
            self.assertFalse(hasattr(module_config, "DOMAIN_HTML"))
            self.assertFalse(hasattr(module_config, "get_html_domain_all_via_github"))

    # ---------- 登录态（v0.7.15 起依赖 2.7.11 的 auth 写回） ----------
    def test_option_auth_login_helper(self):
        option = jmcomic.JmOption.construct({})
        if not hasattr(option, "login_with_option_auth"):
            self.skipTest("jmcomic < 2.7.11 没有 auth 登录接口，插件会退回 client.login()")
        self.assertTrue(hasattr(option, "auth"))
        self.assertTrue(callable(option.login_with_option_auth))

    def test_async_client_registry_has_async_api(self):
        registry = jmcomic.JmModuleConfig.REGISTRY_ASYNC_CLIENT
        self.assertIn("async_api", registry, "下载器依赖 async_api 客户端")

    def test_async_html_registered(self):
        registry = jmcomic.JmModuleConfig.REGISTRY_ASYNC_CLIENT
        if "async_html" not in registry:
            self.skipTest("jmcomic < 2.7.11 没有 async_html")
        self.assertIn("async_html", registry)

    # ---------- 域名刷新（v0.7.31 依赖） ----------
    def test_domain_refresh_symbols(self):
        module_config = jmcomic.JmModuleConfig
        self.assertTrue(
            callable(getattr(module_config, "new_postman", None)),
            "HTML 域名刷新依赖 JmModuleConfig.new_postman",
        )
        self.assertTrue(
            callable(getattr(module_config, "get_html_domain_all", None)),
            "HTML 域名刷新依赖 JmModuleConfig.get_html_domain_all",
        )
        self.assertTrue(
            callable(
                getattr(
                    jmcomic.JmApiClient,
                    "fetch_latest_api_domain_for_module",
                    None,
                )
            ),
            "API 域名刷新依赖 JmApiClient.fetch_latest_api_domain_for_module",
        )

    def test_favorite_folder_management_symbols(self):
        """v0.7.33 起 /jmfav 管理依赖 2.7.15 的写接口；旧版按 hasattr 降级。"""
        if not jmcompat.version_at_least("2.7.15"):
            self.skipTest("jmcomic < 2.7.15 没有收藏夹管理接口")
        for cls in (jmcomic.JmApiClient, jmcomic.JmHtmlClient):
            for name in (
                "create_favorite_folder",
                "rename_favorite_folder",
                "delete_favorite_folder",
                "move_favorite_album",
            ):
                self.assertTrue(
                    hasattr(cls, name), f"{cls.__name__} 缺少 {name}"
                )

    # ---------- 其它已用接口 ----------
    def test_favorite_and_comment_apis(self):
        for name in (
            "favorite_folder",
            "favorite_folder_gen",
            "album_pagination",
            "add_favorite_album",
            "delete_favorite_album",
            "search_site",
            "search_author",
            "search_tag",
            "search_actor",
            "search_work",
            "download_album_cover",
            "get_domain_list",
        ):
            self.assertTrue(
                hasattr(jmcomic.JmApiClient, name),
                f"JmApiClient 缺少 {name}",
            )

    # ---------- 2.7.18 目录规则与实体别名（v0.7.53 适配） ----------
    def test_2_7_18_dir_rule_fields_used_by_plugin(self):
        """插件的目录规则用了 Aid / Pid / Palbum_index；上游删字段会让章节目录名出错。"""
        if not jmcompat.version_at_least("2.7.18"):
            self.skipTest("jmcomic < 2.7.18 无此变更")
        assert hasattr(jmcomic.JmcomicText, "clean_path_segment")
        assert hasattr(jmcomic.DetailEntity, "_FIELD_ALIAS")
        # title 现在是可写的规范名；插件自己读写的是 name 字段
        assert jmcomic.JmPhotoDetail.title.fset is not None
        assert jmcomic.JmAlbumDetail.title.fset is not None
        # 默认规则变了，但不影响插件显式设置的规则
        option = jmcomic.JmOption.construct({})
        assert option.dir_rule.rule_dsl == "Bd / [JM{Pid}] {Ptitle}"
        # 插件规则仍能解析
        plugin_option = jmcomic.JmOption.construct(
            {
                "dir_rule": {
                    "rule": "Bd/JM{Aid}/P{Pid}_第{Palbum_index}话",
                    "base_dir": ".",
                    "normalize_zh": "zh-cn",
                }
            }
        )
        assert plugin_option.dir_rule.rule_dsl == (
            "Bd/JM{Aid}/P{Pid}_第{Palbum_index}话"
        )
        assert hasattr(jmcomic.DetailEntity, "get_dirname")

    # ---------- 2.7.19 章节序号语义（v0.7.54 适配） ----------
    def test_2_7_19_episode_index_is_sequential(self):
        """2.7.19：同 sort 章节按 photo_id 去重保留，Pindex/album_index 归一化为 1..N。

        插件目录命名带 `P{Pid}`（唯一）+ `Palbum_index`（展示序号），
        依赖 `album_index` 与 `list(album)` 位置一致，且 `photo.index` 可读。
        """
        if not jmcompat.version_at_least("2.7.19"):
            self.skipTest("jmcomic < 2.7.19 无此变更")
        album = jmcomic.JmAlbumDetail(
            album_id="1307338",
            scramble_id="220980",
            name="t",
            episode_list=[
                ("1296215", "11", "第11篇"),
                ("1422712", "12", "无修正A"),
                ("1421722", "12", "无修正B"),
                ("1422712", "12", "无修正A"),  # 重复 photo_id（HTML 双套 DOM）
                ("1415764", "13", "无修正C"),
            ],
            page_count=4,
            pub_date="",
            update_date="",
            likes="",
            views="",
            comment_count=0,
            works=[],
            actors=[],
            tags=[],
            authors=[],
            related_list=[],
        )
        # 同 sort 不同章节都要保留（2.7.18 会按 sort 去重丢掉一章）
        assert [ep[0] for ep in album.episode_list] == [
            "1296215",
            "1422712",
            "1421722",
            "1415764",
        ]
        photos = list(album)
        assert [p.album_index for p in photos] == [1, 2, 3, 4]
        assert [p.index for p in photos] == [1, 2, 3, 4]
        # Psort / sort 保留源站原始值
        assert [p.sort for p in photos] == [11, 12, 12, 13]
        # 插件目录规则字段仍可用
        props = photos[2].get_properties_dict()
        assert props["Pindex"] == 3
        assert props["Palbum_index"] == 3
        assert props["Pid"] == "1421722"
        assert "Psort" in props
        # 未关联本子的单章节（series_id==0 即 is_single_album）：sort=2 仍回退为 1
        detached = jmcomic.JmPhotoDetail(
            photo_id="1", scramble_id="1", name="x", series_id="0",
            sort=2, from_album=None,
        )
        assert detached.album_index == 1
        # 2.7.19 永久网域重定向辅助函数
        assert hasattr(jmcomic.JmModuleConfig, "_step_html_redirect")
        assert hasattr(jmcomic.JmModuleConfig, "get_html_domain_all")
        assert hasattr(jmcomic.JmModuleConfig, "get_html_url")


if __name__ == "__main__":
    unittest.main()
