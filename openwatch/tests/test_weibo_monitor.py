import tempfile
import unittest

from database import DatabaseManager
from notification import NotificationSender
from weibo_monitor import WeiboExtensionCollector, WeiboMonitor, normalize_weibo_post


def post(post_id="w1", text="微博正文", created_at="2026-11-08 10:00:00"):
    return {
        "post_id": post_id,
        "text": text,
        "created_at": created_at,
        "url": f"https://weibo.com/5484614914/{post_id}",
        "images": [],
    }


class RecordingNotifier:
    def __init__(self):
        self.posts = []
        self.succeeds = True

    def send_weibo_post(self, payload, account_name):
        self.posts.append((payload, account_name))
        return self.succeeds


class WeiboMonitorTest(unittest.TestCase):
    def setUp(self):
        self.db_file = tempfile.NamedTemporaryFile(suffix=".db")
        self.db = DatabaseManager(self.db_file.name)
        self.notifier = RecordingNotifier()
        self.monitor = WeiboMonitor(self.db, self.notifier)
        self.assertTrue(self.monitor.add_account(
            "5484614914", "测试微博", "https://weibo.com/u/5484614914", interval_seconds=30,
        ))

    def tearDown(self):
        self.db_file.close()

    def test_first_snapshot_creates_baseline_without_delivery(self):
        result = self.monitor.process_snapshot("5484614914", [post()])

        self.assertEqual(result, {"ok": True, "posts_sent": 0, "baselined": True})
        self.assertEqual(self.notifier.posts, [])
        self.assertTrue(self.db.was_weibo_post_recorded("w1", "5484614914"))

    def test_new_post_is_delivered_once_after_baseline(self):
        self.monitor.process_snapshot("5484614914", [post()])

        result = self.monitor.process_snapshot("5484614914", [post("w2", "新的微博")])

        self.assertEqual(result, {"ok": True, "posts_sent": 1})
        self.assertEqual(self.notifier.posts[0][0]["post_id"], "w2")
        self.assertEqual(self.notifier.posts[0][1], "测试微博")
        self.monitor.process_snapshot("5484614914", [post("w2", "新的微博")])
        self.assertEqual(len(self.notifier.posts), 1)

    def test_normalization_strips_html_and_keeps_long_text(self):
        normalized = normalize_weibo_post({
            "id": "w3",
            "text": "<p>第一行<br>第二行</p>",
            "created_at": "刚刚",
            "bid": "ABC123",
            "pics": [{"large": {"url": "https://image.example/w3.jpg"}}],
        }, "5484614914", long_text="<p>完整正文<br>第二段</p>")

        self.assertEqual(normalized["text"], "完整正文\n第二段")
        self.assertEqual(normalized["url"], "https://weibo.com/5484614914/ABC123")
        self.assertEqual(normalized["images"], ["https://image.example/w3.jpg"])

    def test_normalization_formats_weibo_api_timestamp(self):
        normalized = normalize_weibo_post({
            "id": "w4", "bid": "w4", "text": "正文",
            "created_at": "Fri Nov 06 17:57:32 +0800 2026",
        }, "5484614914")
        self.assertEqual(normalized["created_at"], "2026-11-06 17:57:32")


class WeiboNotificationFormatTest(unittest.TestCase):
    def test_bark_keeps_weibo_body_time_image_and_non_default_link(self):
        class Bark:
            name = "bark"

            def __init__(self):
                self.calls = []

            def send(self, *args, **kwargs):
                self.calls.append((args, kwargs))
                return True

        sender = NotificationSender.__new__(NotificationSender)
        bark = Bark()
        sender.channels = [bark]
        payload = post("w3", "微博完整正文")
        payload["images"] = ["https://image.example/w3.jpg"]

        self.assertTrue(sender.send_weibo_post(payload, "测试微博"))
        args, kwargs = bark.calls[0]
        self.assertIn("发布时间：2026-11-08 10:00:00", args[1])
        self.assertIn("微博完整正文", args[1])
        self.assertTrue(args[1].endswith("原文: https://weibo.com/5484614914/w3"))
        self.assertEqual(kwargs["image_url"], "https://image.example/w3.jpg")
        self.assertNotIn("url", kwargs)

    def test_bark_formats_raw_weibo_api_timestamp(self):
        from datetime import datetime

        class Bark:
            name = "bark"

            def __init__(self):
                self.calls = []

            def send(self, *args, **kwargs):
                self.calls.append((args, kwargs))
                return True

        sender = NotificationSender.__new__(NotificationSender)
        bark = Bark()
        sender.channels = [bark]
        payload = post("w4", "微博完整正文", created_at="Mon Dec 21 06:56:24 +0800 2026")
        expected = datetime.strptime(
            "Mon Dec 21 06:56:24 +0800 2026", "%a %b %d %H:%M:%S %z %Y",
        ).astimezone().strftime("%Y-%m-%d %H:%M:%S")

        self.assertTrue(sender.send_weibo_post(payload, "测试微博"))
        args, kwargs = bark.calls[0]
        self.assertIn(f"发布时间：{expected}", args[1])
        self.assertNotIn("+0800", args[1])


class WeiboSubscribeCliTest(unittest.TestCase):
    def test_subscribe_with_name_adds_account_without_opening_a_browser(self):
        import os
        from unittest.mock import patch
        import weibo_monitor

        with tempfile.NamedTemporaryFile(delete=False) as file:
            database_path = file.name
        try:
            db = DatabaseManager(database_path)
            with patch("weibo_monitor.DatabaseManager", return_value=db), patch(
                "weibo_cdp_collector.WeiboCdpCollector.collect_latest",
                side_effect=AssertionError("subscribe --name must not open a browser"),
            ):
                code = weibo_monitor.main([
                    "subscribe", "--uid", "5484614914", "--name", "测试微博",
                    "--profile-url", "https://weibo.com/u/5484614914", "--interval", "30",
                ])
            self.assertEqual(code, 0)
            account = db.get_weibo_account("5484614914")
            self.assertEqual(account["account_name"], "测试微博")
            self.assertEqual(account["interval_seconds"], 30)
            self.assertFalse(account["baseline_ready"])
        finally:
            os.unlink(database_path)


class WeiboExtensionCollectorTest(unittest.TestCase):
    def setUp(self):
        self.db_file = tempfile.NamedTemporaryFile(suffix=".db")
        self.db = DatabaseManager(self.db_file.name)
        self.notifier = RecordingNotifier()
        self.monitor = WeiboMonitor(self.db, self.notifier)
        self.assertTrue(self.monitor.add_account(
            "5484614914", "测试微博", "https://weibo.com/u/5484614914", interval_seconds=60,
        ))
        self.collector = WeiboExtensionCollector(self.db, self.monitor)

    def tearDown(self):
        self.db_file.close()

    def test_dispatches_due_account_and_processes_extension_snapshot(self):
        jobs = self.collector.get_jobs(now=1_000)

        self.assertEqual(jobs, [{
            "uid": "5484614914",
            "account_name": "测试微博",
            "profile_url": "https://weibo.com/u/5484614914",
        }])

        result = self.collector.submit_snapshot({
            "uid": "5484614914",
            "posts": [post()],
        })

        self.assertEqual(result, {"ok": True, "posts_sent": 0, "baselined": True})
        self.assertEqual(self.collector.get_jobs(now=1_059), [])

    def test_status_reports_only_collection_outcome(self):
        self.assertEqual(self.collector.update_status({"state": "collected", "post_count": 3}), {"ok": True})
        self.assertEqual(
            self.collector.get_status(),
            {"ok": True, "state": "collected", "post_count": 3},
        )
        self.assertEqual(
            self.collector.update_status({"state": "unexpected", "post_count": 3}),
            {"ok": False, "reason": "invalid_status"},
        )


if __name__ == "__main__":
    unittest.main()
