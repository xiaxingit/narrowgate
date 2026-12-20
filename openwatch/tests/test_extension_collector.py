import tempfile
import unittest
from unittest.mock import Mock

from database import DatabaseManager
from monitor import Monitor


class ExtensionCollectedPostsTest(unittest.TestCase):
    def make_monitor(self):
        db_file = tempfile.NamedTemporaryFile(suffix=".db")
        self.addCleanup(db_file.close)
        db = DatabaseManager(db_file.name)
        db.add_user("u1", "用户一")

        monitor = Monitor.__new__(Monitor)
        monitor.db = db
        monitor.config = Mock()
        monitor.config.get.return_value = "false"
        monitor.notifier = Mock()
        monitor.notifier.send.return_value = True
        monitor.log_print = Mock()
        return monitor

    def test_process_extension_posts_sends_new_post_and_updates_state(self):
        monitor = self.make_monitor()
        post = {
            "info": {"id": "p1", "ctime": 1_000},
            "abstract": {"content": "新帖子"},
        }

        result = monitor.process_collected_posts("u1", [post], source="extension")

        self.assertTrue(result["ok"])
        self.assertEqual(result["sent"], 1)
        monitor.notifier.send.assert_called_once_with(post, "用户一")
        self.assertTrue(monitor.db.was_post_sent("p1", "u1"))
        user = monitor.db.get_user("u1")
        self.assertEqual(user["last_seen_post_id"], "p1")
        self.assertEqual(user["last_sent_post_id"], "p1")

    def test_process_extension_posts_does_not_resend_last_seen_post(self):
        monitor = self.make_monitor()
        monitor.db.update_user_state("u1", last_seen_id="p1", last_sent_id="p1")
        monitor.db.record_sent_post("p1", "u1", "用户一", "{}")
        post = {
            "info": {"id": "p1", "ctime": 1_000},
            "abstract": {"content": "旧帖子"},
        }

        result = monitor.process_collected_posts("u1", [post], source="extension")

        self.assertTrue(result["ok"])
        self.assertEqual(result["sent"], 0)
        monitor.notifier.send.assert_not_called()

    def test_process_extension_posts_sends_missed_posts_oldest_first(self):
        monitor = self.make_monitor()
        monitor.config.get.return_value = "true"
        monitor.db.update_user_state("u1", last_seen_id="p0", last_sent_id="p0")
        monitor.db.record_sent_post("p0", "u1", "用户一", "{}")
        posts = [
            {"info": {"id": "p3", "ctime": 3_000}, "abstract": {"content": "第三条"}},
            {"info": {"id": "p2", "ctime": 2_000}, "abstract": {"content": "第二条"}},
            {"info": {"id": "p1", "ctime": 1_000}, "abstract": {"content": "第一条"}},
            {"info": {"id": "p0", "ctime": 500}, "abstract": {"content": "已发送"}},
        ]

        result = monitor.process_collected_posts("u1", posts, source="extension")

        self.assertTrue(result["ok"])
        self.assertEqual(result["sent"], 3)
        sent_ids = [call.args[0]["info"]["id"] for call in monitor.notifier.send.call_args_list]
        self.assertEqual(sent_ids, ["p1", "p2", "p3"])
        user = monitor.db.get_user("u1")
        self.assertEqual(user["last_seen_post_id"], "p3")
        self.assertEqual(user["last_sent_post_id"], "p3")

    def test_process_extension_posts_skips_old_posts_when_catchup_is_disabled(self):
        monitor = self.make_monitor()
        monitor.db.update_user_state("u1", last_seen_id="p0", last_sent_id="p0")
        monitor.db.record_sent_post("p0", "u1", "用户一", "{}")
        posts = [
            {"info": {"id": "p3", "ctime": 3_000}, "abstract": {"content": "最新"}},
            {"info": {"id": "p2", "ctime": 2_000}, "abstract": {"content": "旧帖二"}},
            {"info": {"id": "p1", "ctime": 1_000}, "abstract": {"content": "旧帖一"}},
            {"info": {"id": "p0", "ctime": 500}, "abstract": {"content": "已发送"}},
        ]

        result = monitor.process_collected_posts("u1", posts, source="extension")

        self.assertTrue(result["ok"])
        self.assertEqual(result["sent"], 1)
        monitor.notifier.send.assert_called_once_with(posts[0], "用户一")
        self.assertFalse(monitor.db.was_post_sent("p1", "u1"))
        self.assertFalse(monitor.db.was_post_sent("p2", "u1"))
        self.assertTrue(monitor.db.was_post_sent("p3", "u1"))

    def test_catchup_disabled_does_not_fetch_historical_pages(self):
        monitor = self.make_monitor()
        monitor.get_user_posts = Mock(return_value=[])

        self.assertEqual(monitor.catch_up_and_send("u1", "用户一", "p0"), 0)

        monitor.get_user_posts.assert_not_called()
        monitor.notifier.send.assert_not_called()


class ExtensionCollectorTest(unittest.TestCase):
    def test_get_jobs_returns_due_users_and_marks_dispatch_time(self):
        from extension_bridge import ExtensionCollector

        db_file = tempfile.NamedTemporaryFile(suffix=".db")
        self.addCleanup(db_file.close)
        db = DatabaseManager(db_file.name)
        db.add_user("high", "高频", monitor_frequency="high")
        db.add_user("low", "低频", monitor_frequency="low")
        monitor = Mock()

        collector = ExtensionCollector(db, monitor, log=Mock())
        jobs = collector.get_jobs(now=1_000.0)

        self.assertEqual([job["user_code"] for job in jobs], ["high", "low"])

        jobs = collector.get_jobs(now=1_031.0)

        self.assertEqual([job["user_code"] for job in jobs], ["high"])

    def test_submit_posts_delegates_to_monitor(self):
        from extension_bridge import ExtensionCollector

        monitor = Mock()
        monitor.process_collected_posts.return_value = {"ok": True, "sent": 1}
        collector = ExtensionCollector(Mock(), monitor, log=Mock())
        payload = {
            "user_code": "u1",
            "status": "ok",
            "contents": [{"info": {"id": "p1"}}],
        }

        result = collector.submit_posts(payload)

        self.assertEqual(result, {"ok": True, "sent": 1})
        monitor.process_collected_posts.assert_called_once_with(
            "u1",
            [{"info": {"id": "p1"}}],
            source="extension",
        )

    def test_failed_collection_releases_user_for_next_poll(self):
        from extension_bridge import ExtensionCollector

        db_file = tempfile.NamedTemporaryFile(suffix=".db")
        self.addCleanup(db_file.close)
        db = DatabaseManager(db_file.name)
        db.add_user("u1", "用户一", monitor_frequency="high")
        collector = ExtensionCollector(db, Mock(), log=Mock())

        first_jobs = collector.get_jobs(now=1_000.0)
        self.assertEqual([job["user_code"] for job in first_jobs], ["u1"])

        result = collector.submit_posts({
            "user_code": "u1",
            "status": "tab_error",
            "reason": "Frame with ID 0 is showing error page",
        })

        self.assertFalse(result["ok"])
        retry_jobs = collector.get_jobs(now=1_001.0)
        self.assertEqual([job["user_code"] for job in retry_jobs], ["u1"])

    def test_submit_status_logs_plugin_state(self):
        from extension_bridge import ExtensionCollector

        log = Mock()
        collector = ExtensionCollector(Mock(), Mock(), log=log)

        result = collector.submit_status({
            "state": "waiting_for_tab",
            "message": "open one t.10jqka.com.cn tab",
            "dueJobs": 8,
        })

        self.assertEqual(result, {"ok": True})
        log.assert_called_once()
        self.assertIn("waiting_for_tab", log.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
