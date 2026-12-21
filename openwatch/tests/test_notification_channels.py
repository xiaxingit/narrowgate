import json
import tempfile
import unittest
from unittest.mock import Mock, patch
from pathlib import Path
from requests.exceptions import SSLError

from notification import BarkChannel, MacOSChannel, NotificationSender, _format_source_time


class FakeConfig:
    def __init__(self, values=None):
        self.values = values or {}
        self.db = Mock()

    def get(self, key, default=""):
        return self.values.get(key, default)

    def get_log_path(self):
        return "logs/ths-monitor.log"

    def get_pushplus_token(self):
        return "token"

    def get_pushplus_url(self):
        return "https://push.example/send"

    def get_pushplus_channel(self):
        return "clawbot"

    def get_bark_server_url(self):
        return self.get("bark_server_url", "https://api.day.app")

    def get_bark_device_key(self):
        return self.get("bark_device_key", "")

    def get_bark_group(self):
        return self.get("bark_group", "OpenWatch")

    def get_bark_ttl(self):
        return int(self.get("bark_ttl", 600))

    def get_notification_channels(self):
        return self.get("notification_channels", "macos")

    def get_macos_alert_mode(self):
        return self.get("macos_alert_mode", "notification")

    def get_macos_sound(self):
        return self.get("macos_sound", "Glass")

    def get_notification_retention_days(self):
        return int(self.get("notification_retention_days", 7))


class NotificationChannelTest(unittest.TestCase):
    def test_default_channel_is_macos_only(self):
        sender = NotificationSender(config_manager=FakeConfig())

        self.assertEqual([channel.name for channel in sender.channels], ["macos"])

    def test_configured_channels_call_each_enabled_channel(self):
        sender = NotificationSender(
            config_manager=FakeConfig({"notification_channels": "pushplus,macos"})
        )
        sender._build_push_content = Mock(return_value="content")
        sender._build_macos_html_content = Mock(return_value="<html>mac detail</html>")

        post = {
            "info": {"id": "1", "ctime": 1, "jump_url": "https://example.com"},
            "abstract": {"content": "hello"},
        }

        with patch.object(sender.channels[0], "send", return_value=True) as push_send, \
                patch.object(sender.channels[1], "send", return_value=True) as mac_send:
            self.assertTrue(sender.send(post, "用户"))

        push_send.assert_called_once()
        mac_send.assert_called_once()
        self.assertEqual(push_send.call_args.kwargs, {})
        self.assertEqual(mac_send.call_args.kwargs, {"html_content": "<html>mac detail</html>"})

    def test_bark_channel_posts_json_to_push_endpoint(self):
        config = FakeConfig({
            "bark_device_key": "device-key",
            "bark_group": "OpenWatch",
            "bark_ttl": "600",
        })
        response = Mock(status_code=200)
        response.json.return_value = {"code": 200, "message": "success"}

        with patch("notification.requests.post", return_value=response) as post:
            self.assertTrue(BarkChannel(config, Mock()).send("鹤老大", "有新内容"))

        post.assert_called_once_with(
            "https://api.day.app/push",
            json={
                "device_key": "device-key",
                "title": "鹤老大",
                "body": "有新内容",
                "group": "OpenWatch",
                "ttl": 600,
            },
            timeout=10,
        )

    def test_bark_channel_never_sets_default_notification_url(self):
        config = FakeConfig({"bark_device_key": "device-key"})
        response = Mock(status_code=200)
        response.json.return_value = {"code": 200}

        with patch("notification.requests.post", return_value=response) as post:
            self.assertTrue(BarkChannel(config, Mock()).send(
                "鹤老大",
                "有新内容",
                image_url="https://img.mifengs.com/post.jpg",
                url="https://m.mifengs.com/profile/487624097123534701.html",
            ))

        self.assertEqual(post.call_args.kwargs["json"]["image"], "https://img.mifengs.com/post.jpg")
        self.assertNotIn("url", post.call_args.kwargs["json"])

    def test_bark_channel_falls_back_to_get_when_post_transport_fails(self):
        config = FakeConfig({"bark_device_key": "device-key", "bark_group": "OpenWatch", "bark_ttl": "600"})
        curl_result = Mock(returncode=0, stdout=json.dumps({"code": 200}), stderr="")

        with patch("notification.requests.post", side_effect=SSLError("TLS EOF")), \
                patch("notification.subprocess.run", return_value=curl_result) as curl:
            self.assertTrue(BarkChannel(config, Mock()).send("浪浪主升", "休息"))

        command = curl.call_args.args[0]
        self.assertEqual(command[:2], ["curl", "-sS"])
        self.assertIn("/device-key/%E6%B5%AA%E6%B5%AA%E4%B8%BB%E5%8D%87/%E4%BC%91%E6%81%AF", command[-1])
        self.assertIn("group=OpenWatch", command[-1])
        self.assertIn("ttl=600", command[-1])

    def test_bark_channel_is_available_with_other_channels(self):
        sender = NotificationSender(
            config_manager=FakeConfig({
                "notification_channels": "macos,bark",
                "bark_device_key": "device-key",
            })
        )

        self.assertEqual([channel.name for channel in sender.channels], ["macos", "bark"])

    def test_sender_passes_first_public_post_image_to_bark(self):
        sender = NotificationSender(
            config_manager=FakeConfig({
                "notification_channels": "bark",
                "bark_device_key": "device-key",
            })
        )
        sender._build_push_content = Mock(return_value="content")
        post = {
            "info": {"id": "1", "jump_url": "https://m.mifengs.com/profile/1.html"},
            "abstract": {"content": "正文"},
            "image": {"urls": ["file:///private/local.jpg", "https://img.mifengs.com/post.jpg"]},
        }

        with patch.object(sender.channels[0], "send", return_value=True) as bark_send:
            self.assertTrue(sender.send(post, "鹤老大"))

        bark_send.assert_called_once_with(
            "鹤老大",
            "content",
            image_url="https://img.mifengs.com/post.jpg",
        )

    def test_bark_wechat_delivery_includes_article_publish_time(self):
        sender = NotificationSender(
            config_manager=FakeConfig({
                "notification_channels": "bark",
                "bark_device_key": "device-key",
            })
        )
        sender._build_push_content = Mock(return_value="不应发送的摘要")
        post = {
            "info": {"id": "1", "ctime": 1_792_000_000_000, "jump_url": "https://mp.weixin.qq.com/s/example"},
            "title": {"content": "休息"},
            "abstract": {"content": "文章摘要"},
        }

        with patch.object(sender.channels[0], "send", return_value=True) as bark_send:
            self.assertTrue(sender.send_bark(post, "浪浪主升"))

        bark_send.assert_called_once_with(
            "浪浪主升",
            "休息\n发布时间：2026-10-15 01:46:40",
        )
        sender._build_push_content.assert_not_called()

    @patch("notification.subprocess.run")
    @patch("notification.shutil.which", return_value="/usr/local/bin/terminal-notifier")
    def test_macos_channel_uses_terminal_notifier_by_default(self, _which, mock_run):
        config = FakeConfig({"macos_alert_mode": "notification"})
        channel = MacOSChannel(config, Mock())

        self.assertTrue(channel.send("标题", "内容"))

        command = mock_run.call_args.args[0]
        self.assertEqual(command[0], "/usr/local/bin/terminal-notifier")
        self.assertIn("-open", command)
        self.assertIn("-ignoreDnD", command)
        self.assertNotIn("--args", command)

    @patch("notification.subprocess.run")
    @patch("notification.shutil.which", return_value="/usr/local/bin/terminal-notifier")
    def test_macos_channel_can_use_bundled_notifier_app_when_enabled(self, _which, mock_run):
        config = FakeConfig({
            "macos_alert_mode": "notification",
            "macos_use_bundled_notifier": "true",
        })
        channel = MacOSChannel(config, Mock())

        self.assertTrue(channel.send("标题", "内容"))

        command = mock_run.call_args.args[0]
        self.assertEqual(command[0], "/usr/bin/open")
        self.assertIn("THS Monitor Notifier.app", command[command.index("-n") + 1])
        self.assertIn("--notify", command)

    @patch("notification.subprocess.run")
    @patch("notification.shutil.which", return_value="/usr/local/bin/terminal-notifier")
    def test_macos_channel_falls_back_to_terminal_notifier(self, _which, mock_run):
        config = FakeConfig({"macos_alert_mode": "notification"})
        channel = MacOSChannel(config, Mock())
        channel.notifier_app_path = Path("/tmp/missing-notifier.app")

        self.assertTrue(channel.send("标题", "内容"))

        command = mock_run.call_args.args[0]
        self.assertEqual(command[0], "/usr/local/bin/terminal-notifier")
        self.assertIn("-title", command)
        self.assertIn("-message", command)
        self.assertIn("-open", command)
        self.assertIn("-ignoreDnD", command)
        self.assertNotIn("-sender", command)
        self.assertNotIn("-execute", command)
        self.assertNotIn("-appIcon", command)
        self.assertNotIn("--args", command)
        self.assertNotIn("thsmonitor://", command)

    def test_macos_channel_uses_project_bundled_icon(self):
        config = FakeConfig({"macos_alert_mode": "notification"})
        channel = MacOSChannel(config, Mock())

        self.assertIsNotNone(channel.app_icon_path)
        self.assertIn("assets/ths-monitor-icon.png", channel.app_icon_path)
        self.assertNotIn("同花顺.app", channel.app_icon_path)
        self.assertEqual(channel.sender_bundle_id, "com.user.ths-monitor-notifier.v2")

    def test_project_icon_does_not_have_black_corner_canvas(self):
        from PIL import Image

        icon_path = Path(__file__).resolve().parents[1] / "assets" / "ths-monitor-icon.png"
        image = Image.open(icon_path).convert("RGBA")
        corner = image.getpixel((0, 0))

        self.assertGreater(corner[0], 120)
        self.assertGreater(corner[1], 40)
        self.assertLess(corner[2], 80)
        self.assertEqual(corner[3], 255)

    def test_macos_channel_summary_points_to_full_content(self):
        config = FakeConfig({"macos_alert_mode": "notification"})
        channel = MacOSChannel(config, Mock())

        summary = channel._build_summary("一" * 300)

        self.assertLessEqual(len(summary), 220)
        self.assertIn("点击通知查看全文", summary)

    def test_macos_channel_writes_html_detail_page(self):
        config = FakeConfig({"macos_alert_mode": "notification"})
        channel = MacOSChannel(config, Mock())

        path = channel._write_full_content("测试标题", "第一行\n第二行 <tag>")

        self.assertEqual(path.suffix, ".html")
        html = path.read_text(encoding="utf-8")
        self.assertIn("<!doctype html>", html)
        self.assertIn("测试标题", html)
        self.assertIn("第二行 &lt;tag&gt;", html)

    def test_macos_detail_page_uses_openwatch_brand(self):
        config = FakeConfig({"macos_alert_mode": "notification"})
        channel = MacOSChannel(config, Mock())
        with tempfile.TemporaryDirectory() as tmpdir:
            channel.notification_dir = Path(tmpdir)
            path = channel._write_full_content("测试标题", "测试内容")

            html = path.read_text(encoding="utf-8")

        self.assertIn("OpenWatch", html)
        self.assertNotIn("THS Monitor", html)

    def test_macos_html_detail_highlights_stock_links_source_and_embeds_images(self):
        sender = NotificationSender(config_manager=FakeConfig())
        post = {
            "info": {
                "id": "1",
                "ctime": 1789999200000,
                "pc_jump_url": "https://t.10jqka.com.cn/pc/newgroup/discussdetail/contentId_abc",
            },
            "abstract": {
                "content": "光莆股份(300632)道心破碎\n原文里有图片"
            },
            "image": {
                "urls": ["https://u.thsi.cn/imgsrc/example.jpg"]
            },
        }

        detail_html = sender._build_macos_html_content(post, "新时代二十一世打板王", "plain push content")

        self.assertIn('<span class="stock">光莆股份(300632)</span>', detail_html)
        self.assertIn('href="https://t.10jqka.com.cn/pc/newgroup/discussdetail/contentId_abc"', detail_html)
        self.assertIn(">查看原文</a>", detail_html)
        self.assertNotIn(">https://t.10jqka.com.cn/pc/newgroup/discussdetail/contentId_abc<", detail_html)
        self.assertIn('src="https://u.thsi.cn/imgsrc/example.jpg"', detail_html)

    def test_notification_content_prefers_full_detail_over_abstract(self):
        sender = NotificationSender(config_manager=FakeConfig())
        post = {
            "info": {
                "id": "1",
                "ctime": 1789999200000,
                "pc_jump_url": "https://t.10jqka.com.cn/pid_1.shtml",
            },
            "abstract": {"content": "摘要只有一小段"},
            "_detail": {
                "content": "完整正文第一段<br />完整正文第二段<hx_stock>stockName:华工科技,stockCode:000988,market:33</hx_stock>"
            },
        }

        push_content = sender._build_push_content(post, "竞价天花板")
        detail_html = sender._build_macos_html_content(post, "竞价天花板", push_content)

        self.assertIn("完整正文第一段", push_content)
        self.assertIn("完整正文第二段 华工科技(000988)", push_content)
        self.assertNotIn("摘要只有一小段", push_content)
        self.assertIn("完整正文第一段", detail_html)
        self.assertIn('<span class="stock">华工科技(000988)</span>', detail_html)

    def test_push_content_puts_post_text_directly_after_timestamp(self):
        sender = NotificationSender(config_manager=FakeConfig())
        post = {
            "info": {"id": "1", "ctime": 1789999200000},
            "abstract": {"content": "正文第一行"},
        }

        content = sender._build_push_content(post, "t神小弟")

        self.assertRegex(content, r"发布时间：[^\n]+\n正文第一行")
        self.assertNotRegex(content, r"发布时间：[^\n]+\n\n正文第一行")

    def test_pushplus_content_keeps_plain_text_template(self):
        sender = NotificationSender(config_manager=FakeConfig())
        post = {
            "info": {
                "id": "1",
                "ctime": 1789999200000,
                "pc_jump_url": "https://t.10jqka.com.cn/pc/newgroup/discussdetail/contentId_abc",
            },
            "abstract": {"content": "光莆股份(300632)道心破碎"},
            "image": {"urls": ["https://u.thsi.cn/imgsrc/example.jpg"]},
        }

        content = sender._build_push_content(post, "新时代二十一世打板王")

        self.assertIn("原文: https://t.10jqka.com.cn/pc/newgroup/discussdetail/contentId_abc", content)
        self.assertIn("[存在图片]", content)
        self.assertNotIn("查看原文", content)
        self.assertNotIn("<img", content)


class SourceTimeFormatTest(unittest.TestCase):
    def test_timestamps_and_text_times_become_standard_datetime(self):
        from datetime import datetime

        expected = datetime.fromtimestamp(1_700_000_000).strftime("%Y-%m-%d %H:%M:%S")
        self.assertEqual(_format_source_time(1_700_000_000), expected)
        self.assertEqual(_format_source_time("1700000000000"), expected)
        self.assertEqual(_format_source_time("2026-11-23 15:44"), "2026-11-23 15:44:00")
        self.assertEqual(_format_source_time("2026-11-23 15:44:05"), "2026-11-23 15:44:05")
        self.assertEqual(_format_source_time("2026/11/23 15:44"), "2026-11-23 15:44:00")

        aware = datetime.fromisoformat("2026-11-23T15:44:05+08:00").astimezone().strftime("%Y-%m-%d %H:%M:%S")
        self.assertEqual(_format_source_time("2026-11-23T15:44:05+08:00"), aware)
        weibo = datetime.strptime("Mon Dec 21 06:56:24 +0800 2026", "%a %b %d %H:%M:%S %z %Y").astimezone()
        self.assertEqual(_format_source_time("Mon Dec 21 06:56:24 +0800 2026"), weibo.strftime("%Y-%m-%d %H:%M:%S"))

    def test_unparseable_values_return_empty_string(self):
        for value in (None, "", "刚刚", "not a date", True, float("nan")):
            self.assertEqual(_format_source_time(value), "")


if __name__ == "__main__":
    unittest.main()
