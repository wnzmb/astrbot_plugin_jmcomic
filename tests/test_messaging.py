import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent))

import astrbot.api.message_components as Comp  # noqa: E402

from astrbot_plugin_jmcomic.services.messaging import MessagingService  # noqa: E402


class FakeText:
    def safe_text(self, text, simplify=None):
        return text

    def mask_sensitive(self, text):
        return str(text).replace("巨乳", "juru")


class FakeRenderer:
    def __init__(self, result=(b"PNG",)):
        self.result = result
        self.calls = []

    def render(self, text):
        self.calls.append(text)
        return list(self.result) if self.result else None


class FakeEvent:
    def __init__(self, command="/jms 巨乳"):
        self.message_str = command

    def plain_result(self, text):
        return ("plain", text)

    def chain_result(self, chain):
        return ("chain", chain)


def make_service(enabled=True, renderer=None):
    settings = SimpleNamespace(output_image=enabled, sensitive_filter=True)
    renderer = renderer or FakeRenderer()
    return MessagingService(settings, FakeText(), renderer), renderer


class MessagingImageTest(unittest.TestCase):
    def test_short_progress_stays_text_and_masks(self):
        service, renderer = make_service()
        result = service.plain(FakeEvent(), "🔍 全站搜索巨乳（最新，第1页）...")

        self.assertEqual(result[0], "plain")
        self.assertIn("juru", result[1])
        self.assertEqual(renderer.calls, [])

    def test_long_search_result_becomes_image_with_raw_text(self):
        service, renderer = make_service()
        text = "全站搜索：巨乳（最新）\n1. [JM1] 巨乳标题\n2. [JM2] 第二本"
        result = service.plain(FakeEvent(), text)

        self.assertEqual(result[0], "chain")
        self.assertEqual(len(result[1]), 1)
        self.assertIsInstance(result[1][0], Comp.Image)
        self.assertIn("巨乳", renderer.calls[0])

    def test_long_single_line_progress_stays_text(self):
        service, renderer = make_service()
        text = "🔍 全站搜索" + "很长的关键词" * 30 + "（最新，第1页）..."
        result = service.plain(FakeEvent(), text)

        self.assertEqual(result[0], "plain")
        self.assertEqual(renderer.calls, [])

    def test_download_command_stays_text(self):
        service, renderer = make_service()
        text = "下载完成：成功 2/2 个目标\n发送 2 个文件，总计 1.5MB"
        result = service.plain(FakeEvent("/jm 1,2"), text)

        self.assertEqual(result[0], "plain")
        self.assertEqual(renderer.calls, [])

    def test_favorite_write_stays_text(self):
        service, renderer = make_service()
        text = "✅ 已新建收藏夹「测试」\n\n⭐ 我的收藏夹文件夹：\n  📁 [ID:1] 测试"
        result = service.plain(FakeEvent("/jmfav mk 测试"), text)

        self.assertEqual(result[0], "plain")
        self.assertEqual(renderer.calls, [])

    def test_favorite_add_already_favorited_renders_image(self):
        """`ℹ️ 已经在收藏夹里` 同样带收藏列表，应与 `✅` 分支一致转图。"""
        service, renderer = make_service()
        text = "ℹ️ JM123 已经在收藏夹里了\n\n⭐ 未分组收藏 [ID:0]（本页 5 本）"
        result = service.plain(FakeEvent("/jmfav add 123"), text)

        self.assertEqual(result[0], "chain")
        self.assertEqual(len(renderer.calls), 1)

    def test_favorite_del_not_favorited_renders_image(self):
        service, renderer = make_service()
        text = "ℹ️ JM123 本来就不在收藏夹里，无需移除\n\n⭐ 未分组收藏 [ID:0]"
        result = service.plain(FakeEvent("/jmfav del 123"), text)

        self.assertEqual(result[0], "chain")
        self.assertEqual(len(renderer.calls), 1)

    def test_favorite_add_single_line_info_stays_text(self):
        """列表刷新失败只剩单行 `ℹ️` 时仍是文本，不把一句提示画成图。"""
        service, renderer = make_service()
        result = service.plain(
            FakeEvent("/jmfav add 123"), "ℹ️ JM123 已经在收藏夹里了"
        )

        self.assertEqual(result[0], "plain")
        self.assertEqual(renderer.calls, [])

    def test_favorite_rename_info_stays_text(self):
        service, renderer = make_service()
        text = "ℹ️ 收藏夹 [ID:1] 名称未变化\n\n⭐ 我的收藏夹文件夹：\n  📁 [ID:1] 测试夹"
        result = service.plain(FakeEvent("/jmfav rename 1 测试夹"), text)

        self.assertEqual(result[0], "plain")
        self.assertEqual(renderer.calls, [])

    def test_favorite_add_invalid_id_stays_text(self):
        service, renderer = make_service()
        result = service.plain(
            FakeEvent("/jmfav add 123"), "❌ 漫画ID必须是大于 0 的数字"
        )

        self.assertEqual(result[0], "plain")
        self.assertEqual(renderer.calls, [])

    def test_subscription_add_usage_stays_text(self):
        service, renderer = make_service()
        text = "用法：\n  /jmsub <漫画id> 订阅更新\n  /jmsub list"
        result = service.plain(FakeEvent("/jmsub add 123"), text)

        self.assertEqual(result[0], "plain")
        self.assertEqual(renderer.calls, [])

    def test_subscription_entry_renders_image(self):
        service, renderer = make_service()
        text = "✅ 已订阅：《测试》JM123\n当前 172 话，后台每 1 小时检查一次"
        result = service.plain(FakeEvent("/jmsub 123"), text)

        self.assertEqual(result[0], "chain")
        self.assertEqual(len(renderer.calls), 1)

    def test_subscription_delete_renders_image(self):
        service, renderer = make_service()
        result = service.plain(
            FakeEvent("/jmsub del 123"), "✅ 已取消订阅 JM123"
        )

        self.assertEqual(result[0], "chain")
        self.assertEqual(len(renderer.calls), 1)

    def test_subscription_delete_missing_stays_text(self):
        service, renderer = make_service()
        result = service.plain(
            FakeEvent("/jmsub del 123"), "ℹ️ 当前会话没有订阅 JM123"
        )

        self.assertEqual(result[0], "plain")
        self.assertEqual(renderer.calls, [])

    def test_subscription_list_can_render_image(self):
        service, renderer = make_service()
        text = "🔔 当前订阅\n1. JM123 标题\n2. JM456 标题"
        result = service.plain(FakeEvent("/jmsub list"), text)

        self.assertEqual(result[0], "chain")
        self.assertEqual(len(renderer.calls), 1)

    def test_error_and_usage_prompts_stay_text(self):
        service, renderer = make_service()
        text = "⚠️ 页码必须是大于 0 的整数\n用法：/jms <关键词> [页码] [排序]"
        result = service.plain(FakeEvent("/jms 纯爱 0"), text)

        self.assertEqual(result[0], "plain")
        self.assertEqual(renderer.calls, [])

    def test_chapter_id_hint_stays_text(self):
        service, renderer = make_service()
        text = "❌ JM275013 看起来是章节ID\n请改用父本 JM43164 或 /jmv 43164"
        result = service.plain(FakeEvent("/jmv 275013"), text)

        self.assertEqual(result[0], "plain")
        self.assertEqual(renderer.calls, [])

    def test_plain_jmfav_stays_text(self):
        service, renderer = make_service()
        text = "⭐ 我的收藏夹文件夹：\n\n  📁 [ID:1] 测试夹\n\n💡 用法提示"
        result = service.plain(FakeEvent("/jmfav"), text)

        self.assertEqual(result[0], "plain")
        self.assertEqual(renderer.calls, [])

    def test_jmfav_list_can_render_image(self):
        service, renderer = make_service()
        text = "⭐ 未分组收藏 [ID:0]（共5本）\n1. [JM1] 巨乳标题"
        result = service.plain(FakeEvent("/jmfav list 0"), text)

        self.assertEqual(result[0], "chain")
        self.assertEqual(len(renderer.calls), 1)

    def test_jmfav_text_is_masked(self):
        service, _renderer = make_service()
        event = FakeEvent("/jmfav list 0")

        self.assertEqual(service.output_text(event, "巨乳"), "juru")

    def test_renderer_failure_falls_back_to_text(self):
        service, _renderer = make_service(renderer=FakeRenderer(result=None))
        text = "全站搜索：巨乳（最新）\n1. [JM1] 巨乳标题\n2. [JM2] 第二本"
        result = service.plain(FakeEvent(), text)

        self.assertEqual(result[0], "plain")
        self.assertIn("juru", result[1])

    def test_image_mode_disabled_keeps_text(self):
        service, renderer = make_service(enabled=False)
        text = "全站搜索：巨乳（最新）\n1. [JM1] 巨乳标题"
        result = service.plain(FakeEvent(), text)

        self.assertEqual(result[0], "plain")
        self.assertEqual(renderer.calls, [])

    def test_build_chain_force_text(self):
        service, _renderer = make_service()
        chain = service.build_chain("jmlist", "巨乳\n第二行", force_text=True)

        self.assertEqual(len(chain), 1)
        self.assertIsInstance(chain[0], Comp.Plain)
        self.assertIn("juru", chain[0].text)

    def test_build_chain_can_render_image(self):
        service, renderer = make_service()
        chain = service.build_chain("jmlist", "巨乳\n第二行")

        self.assertEqual(len(chain), 1)
        self.assertIsInstance(chain[0], Comp.Image)
        self.assertIn("巨乳", renderer.calls[0])

    def test_file_chain_keeps_components(self):
        service, renderer = make_service()
        file_component = Comp.File(file="x.pdf", name="x.pdf")
        result = service.chain(
            FakeEvent("/jm 1"),
            [Comp.Plain("巨乳"), file_component],
        )

        self.assertEqual(result[0], "chain")
        self.assertIsInstance(result[1][0], Comp.Plain)
        self.assertIn("juru", result[1][0].text)
        self.assertIs(result[1][1], file_component)
        self.assertEqual(renderer.calls, [])


if __name__ == "__main__":
    unittest.main()
