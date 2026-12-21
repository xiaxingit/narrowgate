import json
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, ProxyHandler, build_opener

import openwatch
from database import DatabaseManager
from douyin_monitor import (
    DouyinBridgeServer,
    DouyinExtensionCollector,
    DouyinMonitor,
    normalize_sec_uid,
)
from notification import NotificationSender


SEC_UID = "MS4wLjABAAAA-test-sec-uid"


def video(aweme_id="v1", desc="视频文案", create_time=1_000, media_type="video", **extra):
    item = {
        "aweme_id": aweme_id,
        "desc": desc,
        "create_time": create_time,
        "media_type": media_type,
        "duration_ms": 15000,
        "cover_url": "https://image.example/cover.jpg",
        "video_url": "https://video.example/play.mp4?sign=temporary",
    }
    item.update(extra)
    return item


class RecordingNotifier:
    def __init__(self):
        self.videos = []
        self.login_alerts = []
        self.succeeds = True

    def send_douyin_video(self, payload, account_name):
        self.videos.append((payload, account_name))
        return self.succeeds

    def send_douyin_login_required(self, account_name):
        self.login_alerts.append(account_name)
        return self.succeeds


class NormalizeSecUidTest(unittest.TestCase):
    def test_accepts_bare_sec_uid_and_profile_url_while_dropping_query(self):
        self.assertEqual(normalize_sec_uid(SEC_UID), SEC_UID)
        self.assertEqual(
            normalize_sec_uid(f"https://www.douyin.com/user/{SEC_UID}?from_tab_name=main&vid=123"),
            SEC_UID,
        )
        self.assertEqual(normalize_sec_uid("not a sec uid!"), "")
        self.assertEqual(normalize_sec_uid(""), "")


class DouyinMonitorTest(unittest.TestCase):
    def setUp(self):
        self.db_file = tempfile.NamedTemporaryFile(suffix=".db")
        self.db = DatabaseManager(self.db_file.name)
        self.notifier = RecordingNotifier()
        self.monitor = DouyinMonitor(self.db, self.notifier)

    def tearDown(self):
        self.db_file.close()

    def add_account(self):
        self.assertTrue(self.monitor.add_account(
            SEC_UID, "测试博主", f"https://www.douyin.com/user/{SEC_UID}?from_tab_name=main", interval_seconds=60,
        ))

    def test_add_account_stores_canonical_profile_url_without_query(self):
        self.add_account()

        account = self.db.get_douyin_account(SEC_UID)
        self.assertEqual(account["profile_url"], f"https://www.douyin.com/user/{SEC_UID}")
        self.assertEqual(account["interval_seconds"], 60)
        self.assertEqual(account["baseline_ready"], 0)

    def test_add_account_accepts_profile_url_as_sec_uid(self):
        self.assertTrue(self.monitor.add_account(
            f"https://www.douyin.com/user/{SEC_UID}?vid=9", "测试博主",
        ))
        self.assertIsNotNone(self.db.get_douyin_account(SEC_UID))

    def test_first_snapshot_only_builds_baseline(self):
        self.add_account()

        result = self.monitor.process_snapshot(SEC_UID, [video()])

        self.assertEqual(result, {"ok": True, "videos_sent": 0, "baselined": True})
        self.assertEqual(self.notifier.videos, [])
        self.assertTrue(self.db.was_douyin_video_recorded("v1", SEC_UID))
        self.assertTrue(self.db.get_douyin_account(SEC_UID)["baseline_ready"])
        row = self.db.get_douyin_video("v1", SEC_UID)
        self.assertEqual(row["delivery_state"], "baseline")
        self.assertIsNone(row["analysis_state"])

    def test_empty_snapshot_does_not_complete_baseline(self):
        self.add_account()

        result = self.monitor.process_snapshot(SEC_UID, [])

        self.assertEqual(result, {"ok": False, "reason": "empty_items", "videos_sent": 0})
        self.assertFalse(self.db.get_douyin_account(SEC_UID)["baseline_ready"])

    def test_new_video_is_enqueued_once_for_analysis_without_title_push(self):
        self.add_account()
        self.monitor.process_snapshot(SEC_UID, [video()], now=2_100)

        result = self.monitor.process_snapshot(SEC_UID, [video(), video("v2", "新视频")], now=2_200)

        self.assertEqual(result, {"ok": True, "videos_sent": 1})
        self.assertEqual(self.notifier.videos, [])
        row = self.db.get_douyin_video("v2", SEC_UID)
        self.assertEqual(row["delivery_state"], "pending")
        self.assertEqual(row["analysis_state"], "pending")

        self.monitor.process_snapshot(SEC_UID, [video(), video("v2", "新视频")], now=2_300)
        self.assertEqual(self.notifier.videos, [])
        self.assertEqual(self.db.get_douyin_video("v2", SEC_UID)["analysis_state"], "pending")

    def test_duplicate_ids_in_one_snapshot_are_enqueued_once(self):
        self.add_account()
        self.monitor.process_snapshot(SEC_UID, [video()], now=2_100)

        result = self.monitor.process_snapshot(SEC_UID, [video("v2", "新视频"), video("v2", "新视频")], now=2_200)

        self.assertEqual(result, {"ok": True, "videos_sent": 1})
        self.assertEqual(self.db.get_douyin_video("v2", SEC_UID)["analysis_state"], "pending")
        self.assertEqual(self.notifier.videos, [])

    def test_unseen_video_outside_freshness_window_stays_silent(self):
        self.add_account()
        self.monitor.process_snapshot(SEC_UID, [video()], now=2_000_000_000.0)

        result = self.monitor.process_snapshot(
            SEC_UID,
            [video("v2", "旧视频", create_time=1_900_000_000), video("v3", "新视频", create_time=1_999_999_900)],
            now=2_000_000_000.0,
        )

        self.assertEqual(result, {"ok": True, "videos_sent": 1})
        self.assertEqual(self.notifier.videos, [])
        self.assertTrue(self.db.was_douyin_video_recorded("v2", SEC_UID))
        self.assertIsNone(self.db.get_douyin_video("v2", SEC_UID)["analysis_state"])
        self.assertEqual(self.db.get_douyin_video("v3", SEC_UID)["analysis_state"], "pending")

    def test_enqueue_failure_releases_claim_for_retry(self):
        self.add_account()
        self.monitor.process_snapshot(SEC_UID, [video()], now=2_100)

        with patch.object(self.db, "enqueue_douyin_analysis", return_value=False):
            failed = self.monitor.process_snapshot(SEC_UID, [video("v2")], now=2_200)
        self.assertEqual(failed, {"ok": False, "videos_sent": 0})
        self.assertFalse(self.db.was_douyin_video_recorded("v2", SEC_UID))

        retried = self.monitor.process_snapshot(SEC_UID, [video("v2")], now=2_300)
        self.assertEqual(retried, {"ok": True, "videos_sent": 1})
        self.assertEqual(self.db.get_douyin_video("v2", SEC_UID)["analysis_state"], "pending")

    def test_snapshot_refreshes_video_data_for_unfinished_analysis(self):
        self.add_account()
        self.monitor.process_snapshot(SEC_UID, [video()], now=2_100)
        self.monitor.process_snapshot(
            SEC_UID, [video(), video("v2", video_url="https://video.example/old.mp4?sign=old")], now=2_200,
        )
        self.db.finish_douyin_analysis("v2", SEC_UID, state="failed", error="llm_not_configured")

        result = self.monitor.process_snapshot(
            SEC_UID, [video(), video("v2", video_url="https://video.example/new.mp4?sign=new")], now=2_300,
        )

        self.assertEqual(result, {"ok": True, "videos_sent": 0})
        stored = self.db.get_douyin_video("v2", SEC_UID)
        self.assertEqual(stored["analysis_state"], "failed")
        self.assertEqual(json.loads(stored["video_data"])["video_url"], "https://video.example/new.mp4?sign=new")


class DouyinNotificationFormatTest(unittest.TestCase):
    def make_sender(self):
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
        return sender, bark

    def test_video_notification_keeps_desc_time_cover_and_source_link(self):
        sender, bark = self.make_sender()

        self.assertTrue(sender.send_douyin_video(video(create_time=1_700_000_000), "测试博主"))
        args, kwargs = bark.calls[0]
        self.assertEqual(args[0], "测试博主")
        self.assertIn("发布时间：", args[1])
        self.assertIn("视频文案", args[1])
        self.assertTrue(args[1].endswith("原文: https://www.douyin.com/video/v1"))
        self.assertEqual(kwargs["image_url"], "https://image.example/cover.jpg")
        self.assertNotIn("url", kwargs)

    def test_summary_notification_formats_fields_and_truncates(self):
        sender, bark = self.make_sender()
        summary = {
            "one_line": "看好银行板块",
            "stance": "看多",
            "key_points": ["息差企稳", "估值修复"],
            "sectors": ["银行"],
            "tickers": ["平安银行"],
            "quotes": ["底部已经出现"],
            "risks": ["宏观走弱"],
        }

        self.assertTrue(sender.send_douyin_summary(video(), "测试博主", summary))
        args, kwargs = bark.calls[0]
        self.assertEqual(args[0], "测试博主｜视频观点")
        self.assertRegex(args[1], r"发布时间：\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}")
        self.assertIn("结论：看好银行板块", args[1])
        self.assertIn("方向：看多", args[1])
        self.assertIn("1. 息差企稳", args[1])
        self.assertIn("板块：银行", args[1])
        self.assertIn("标的：平安银行", args[1])
        self.assertIn("「底部已经出现」", args[1])
        self.assertIn("风险/保留：宏观走弱", args[1])
        self.assertTrue(args[1].endswith("原文: https://www.douyin.com/video/v1"))
        self.assertNotIn("url", kwargs)

        long_summary = dict(summary, key_points=["很长的观点" * 100] * 4)
        self.assertTrue(sender.send_douyin_summary(video(), "测试博主", long_summary))
        self.assertIn("（内容过长，已截断）", bark.calls[1][0][1])

    def test_transcript_and_login_notifications(self):
        sender, bark = self.make_sender()

        self.assertTrue(sender.send_douyin_transcript(video(), "测试博主", "口播逐字稿"))
        args, kwargs = bark.calls[0]
        self.assertEqual(args[0], "测试博主｜视频文字稿")
        self.assertRegex(args[1], r"发布时间：\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}")
        self.assertIn("口播逐字稿", args[1])
        self.assertTrue(args[1].endswith("原文: https://www.douyin.com/video/v1"))
        self.assertNotIn("url", kwargs)

        self.assertTrue(sender.send_douyin_login_required("测试博主"))
        args, kwargs = bark.calls[1]
        self.assertEqual(args[0], "测试博主｜登录提醒")
        self.assertIn("登录", args[1])
        self.assertNotIn("url", kwargs)


class DouyinExtensionCollectorTest(unittest.TestCase):
    def setUp(self):
        self.db_file = tempfile.NamedTemporaryFile(suffix=".db")
        self.db = DatabaseManager(self.db_file.name)
        self.notifier = RecordingNotifier()
        self.monitor = DouyinMonitor(self.db, self.notifier)
        self.assertTrue(self.monitor.add_account(SEC_UID, "测试博主", interval_seconds=60))
        self.collector = DouyinExtensionCollector(self.db, self.monitor)

    def tearDown(self):
        self.db_file.close()

    def test_due_job_contains_only_public_account_identity(self):
        jobs = self.collector.get_jobs(now=1_000)

        self.assertEqual(jobs, [{
            "sec_uid": SEC_UID,
            "account_name": "测试博主",
            "profile_url": f"https://www.douyin.com/user/{SEC_UID}",
        }])
        self.assertEqual(self.collector.get_jobs(now=1_059), [])
        self.assertEqual(len(self.collector.get_jobs(now=1_060)), 1)

    def test_snapshot_is_delegated_and_clears_login_alert(self):
        self.db.set_config(f"douyin_login_alerted:{SEC_UID}", "1")

        result = self.collector.submit_snapshot({"sec_uid": SEC_UID, "status": "ok", "items": [video()]})

        self.assertEqual(result, {"ok": True, "videos_sent": 0, "baselined": True})
        self.assertFalse(self.db.get_config(f"douyin_login_alerted:{SEC_UID}"))

    def test_login_problem_alerts_once_until_a_successful_snapshot_recovers(self):
        first = self.collector.submit_snapshot({
            "sec_uid": SEC_UID, "status": "login_required", "reason": "douyin_login_session_missing", "items": [],
        })
        second = self.collector.submit_snapshot({
            "sec_uid": SEC_UID, "status": "login_required", "reason": "douyin_login_session_missing", "items": [],
        })

        self.assertEqual(first, {"ok": False, "reason": "douyin_login_session_missing", "videos_sent": 0})
        self.assertFalse(second["ok"])
        self.assertEqual(self.notifier.login_alerts, ["测试博主"])

        recovered = self.collector.submit_snapshot({"sec_uid": SEC_UID, "status": "ok", "items": [video()]})
        self.assertTrue(recovered["ok"])

        self.collector.submit_snapshot({
            "sec_uid": SEC_UID, "status": "login_required", "reason": "douyin_login_session_missing", "items": [],
        })
        self.assertEqual(self.notifier.login_alerts, ["测试博主", "测试博主"])

    def test_failed_snapshot_releases_dispatch_for_retry(self):
        self.collector.get_jobs(now=1_000)
        self.collector.submit_snapshot({"sec_uid": SEC_UID, "status": "ok", "items": [video()]})
        self.assertEqual(self.collector.get_jobs(now=1_010), [])
        self.assertNotifierRetry()

    def assertNotifierRetry(self):
        self.collector.submit_snapshot({"sec_uid": SEC_UID, "status": "error", "reason": "timeout", "items": []})
        self.assertEqual(len(self.collector.get_jobs(now=1_020)), 1)

    def test_status_keeps_only_safe_collection_diagnostics(self):
        self.assertEqual(self.collector.submit_status({
            "state": "collected", "item_count": 2, "response_item_count": 4, "dom_item_count": 1,
            "url": "https://www.douyin.com/user/secret?xsec_token=must-not-persist",
        }), {"ok": True})
        self.assertEqual(self.collector.get_status(), {
            "ok": True, "state": "collected", "item_count": 2, "response_item_count": 4, "dom_item_count": 1,
        })
        self.assertEqual(self.collector.submit_status({"state": "collection_failed", "item_count": 2}), {"ok": True})
        status = self.collector.get_status()
        self.assertEqual(status["state"], "collection_failed")
        self.assertEqual(status["response_item_count"], 4)
        self.assertEqual(status["dom_item_count"], 1)
        self.assertEqual(self.collector.submit_status({"state": "unexpected", "item_count": 0}), {
            "ok": False, "reason": "invalid_status",
        })


class DouyinBridgeServerTest(unittest.TestCase):
    def setUp(self):
        self.db_file = tempfile.NamedTemporaryFile(suffix=".db")
        self.db = DatabaseManager(self.db_file.name)
        self.notifier = RecordingNotifier()
        self.monitor = DouyinMonitor(self.db, self.notifier)
        self.assertTrue(self.monitor.add_account(SEC_UID, "测试博主", interval_seconds=60))
        self.collector = DouyinExtensionCollector(self.db, self.monitor)
        self.server = DouyinBridgeServer(self.collector, port=0)
        self.port = self.server.start()
        self.opener = build_opener(ProxyHandler({}))

    def tearDown(self):
        self.server.stop()
        self.db_file.close()

    def request(self, path, method="GET", body=None):
        data = None if body is None else json.dumps(body).encode("utf-8")
        request = Request(
            f"http://127.0.0.1:{self.port}{path}", data=data, method=method,
            headers={"Content-Type": "application/json"},
        )
        try:
            with self.opener.open(request, timeout=5) as response:
                return response.status, json.loads(response.read().decode("utf-8"))
        except HTTPError as error:
            return error.code, json.loads(error.read().decode("utf-8"))

    def test_bridge_serves_health_jobs_status_and_snapshot(self):
        status, data = self.request("/health")
        self.assertEqual(status, 200)
        self.assertEqual(data, {"ok": True, "service": "openwatch-douyin-extension"})

        status, data = self.request("/douyin/jobs")
        self.assertEqual(status, 200)
        self.assertEqual(data["jobs"][0]["sec_uid"], SEC_UID)

        status, data = self.request("/douyin/snapshot", "POST", {"sec_uid": SEC_UID, "status": "ok", "items": [video()]})
        self.assertEqual(status, 200)
        self.assertTrue(data["baselined"])

        status, data = self.request("/douyin/status", "POST", {"state": "collected", "item_count": 1})
        self.assertEqual((status, data), (200, {"ok": True}))
        status, data = self.request("/douyin/status")
        self.assertEqual(data["state"], "collected")

        status, data = self.request("/douyin/status", "POST", {"state": "bad", "item_count": 1})
        self.assertEqual(status, 422)

        status, data = self.request("/douyin/snapshot", "POST", {"sec_uid": SEC_UID, "status": "login_required"})
        self.assertEqual(status, 422)
        self.assertEqual(len(self.notifier.login_alerts), 1)


class DouyinCliTest(unittest.TestCase):
    def test_douyin_source_is_forwarded_to_its_cli(self):
        with patch("openwatch.douyin_monitor.main", return_value=0) as command:
            result = openwatch.main(["douyin", "list"])

        self.assertEqual(result, 0)
        command.assert_called_once_with(["list"])

    def test_add_accepts_profile_url_with_query_and_strips_it(self):
        import douyin_monitor

        with tempfile.NamedTemporaryFile(delete=False) as file:
            database_path = file.name
        try:
            db = DatabaseManager(database_path)
            with patch("douyin_monitor.DatabaseManager", return_value=db):
                code = douyin_monitor.main([
                    "add", "--sec-uid", f"https://www.douyin.com/user/{SEC_UID}?from_tab_name=main",
                    "--name", "测试博主", "--interval", "120",
                ])
            self.assertEqual(code, 0)
            account = db.get_douyin_account(SEC_UID)
            self.assertEqual(account["account_name"], "测试博主")
            self.assertEqual(account["interval_seconds"], 120)
            self.assertEqual(account["profile_url"], f"https://www.douyin.com/user/{SEC_UID}")
            self.assertFalse(account["baseline_ready"])
        finally:
            os.unlink(database_path)

    def test_config_command_never_prints_api_key(self):
        import io
        from contextlib import redirect_stdout
        import douyin_monitor

        class FakeConfig:
            def __init__(self, _db):
                self.values = {
                    "llm_provider": "api",
                    "llm_api_key": "sk-secret-key",
                    "llm_api_model": "my-model",
                    "douyin_asr_model": "iic/SenseVoiceSmall",
                }

            def get(self, key, default=""):
                return self.values.get(key, default)

        output = io.StringIO()
        with patch("douyin_monitor.DatabaseManager", return_value=object()), patch(
            "douyin_monitor.ConfigManager", FakeConfig,
        ), redirect_stdout(output):
            code = douyin_monitor.main(["config"])

        self.assertEqual(code, 0)
        printed = output.getvalue()
        self.assertNotIn("sk-secret-key", printed)
        data = json.loads(printed)
        self.assertTrue(data["llm_configured"])
        self.assertEqual(data["llm_provider"], "api")
        self.assertEqual(data["douyin_asr_model"], "iic/SenseVoiceSmall")

    def test_set_config_rejects_api_key_and_accepts_asr_model(self):
        import io
        from contextlib import redirect_stdout
        import douyin_monitor

        with patch("douyin_monitor.DatabaseManager", return_value=object()):
            with self.assertRaises(SystemExit):
                douyin_monitor.main(["set-config", "--key", "douyin_llm_api_key", "--value", "sk-x"])

        class FakeConfig:
            def __init__(self, _db):
                self.values = {}

            def set(self, key, value):
                self.values[key] = value
                return True

        config = FakeConfig(None)
        output = io.StringIO()
        with patch("douyin_monitor.DatabaseManager", return_value=object()), patch(
            "douyin_monitor.ConfigManager", return_value=config,
        ), redirect_stdout(output):
            code = douyin_monitor.main([
                "set-config", "--key", "douyin_asr_model", "--value", "iic/OtherModel",
            ])
        self.assertEqual(code, 0)
        self.assertEqual(config.values["douyin_asr_model"], "iic/OtherModel")


if __name__ == "__main__":
    unittest.main()
