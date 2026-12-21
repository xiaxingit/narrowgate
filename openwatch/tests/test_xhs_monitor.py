import json
import tempfile
import unittest
from unittest.mock import Mock

from database import DatabaseManager
from notification import NotificationSender
from xhs_monitor import XhsMonitor
import openwatch


def note(note_id="note-1", title="一篇笔记", desc="笔记正文", published_at=1_000):
    return {
        "note_id": note_id,
        "title": title,
        "desc": desc,
        "cover_url": "https://image.example/note.jpg",
        "published_at": published_at,
    }


def author_comment(comment_id="comment-1", note_id="note-1", content="作者的一条一级评论", created_at=2_000):
    return {
        "comment_id": comment_id,
        "note_id": note_id,
        "user_id": "target-user",
        "content": content,
        "created_at": created_at,
        "note_title": "一篇笔记",
    }


class RecordingNotifier:
    def __init__(self):
        self.notes = []
        self.comments = []
        self.login_alerts = []
        self.succeeds = True

    def send_xhs_note(self, payload, account_name):
        self.notes.append((payload, account_name))
        return self.succeeds

    def send_xhs_author_comment(self, payload, account_name):
        self.comments.append((payload, account_name))
        return self.succeeds

    def send_xhs_login_required(self, account_name):
        self.login_alerts.append(account_name)
        return self.succeeds


class XhsMonitorTest(unittest.TestCase):
    def setUp(self):
        self.db_file = tempfile.NamedTemporaryFile(suffix=".db")
        self.db = DatabaseManager(self.db_file.name)
        self.notifier = RecordingNotifier()
        self.monitor = XhsMonitor(self.db, self.notifier)
        self.assertTrue(self.monitor.add_account(
            "target-user", "27760762734", "CC不吃香菇", "https://xhslink.cn/o/example", interval_seconds=30,
        ))

    def tearDown(self):
        self.db_file.close()

    def test_first_snapshot_only_builds_baseline(self):
        result = self.monitor.process_snapshot("target-user", [note()], [author_comment()])

        self.assertTrue(result["ok"])
        self.assertEqual(result["notes_sent"], 0)
        self.assertEqual(result["comments_sent"], 0)
        self.assertEqual(self.notifier.notes, [])
        self.assertEqual(self.notifier.comments, [])
        self.assertTrue(self.db.was_xhs_note_recorded("note-1", "target-user"))
        self.assertTrue(self.db.was_xhs_comment_recorded("comment-1", "target-user"))

    def test_first_snapshot_only_baselines_newest_two_notes(self):
        result = self.monitor.process_snapshot("target-user", [
            note("note-old", "历史笔记", published_at=100),
            note("note-1", "一篇笔记", published_at=2_000),
            note("note-2", "另一篇", published_at=3_000),
        ], [author_comment("comment-old", "note-old"), author_comment("comment-1", "note-1")])

        self.assertTrue(result["ok"])
        self.assertEqual(result["notes_sent"], 0)
        self.assertTrue(self.db.was_xhs_note_recorded("note-2", "target-user"))
        self.assertTrue(self.db.was_xhs_note_recorded("note-1", "target-user"))
        self.assertFalse(self.db.was_xhs_note_recorded("note-old", "target-user"))
        self.assertTrue(self.db.was_xhs_comment_recorded("comment-1", "target-user"))
        self.assertFalse(self.db.was_xhs_comment_recorded("comment-old", "target-user"))

    def test_snapshot_ignores_history_beyond_latest_two_notes_and_their_comments(self):
        self.monitor.process_snapshot("target-user", [note("note-1", "基线", published_at=1_000)], [])

        result = self.monitor.process_snapshot("target-user", [
            note("note-old", "历史笔记", published_at=500),
            note("note-1", "基线", published_at=1_000),
            note("note-3", "第三篇", published_at=3_000),
            note("note-2", "第二篇", published_at=2_000),
        ], [
            author_comment("comment-old", "note-old"),
            author_comment("comment-2", "note-2"),
            author_comment("comment-3", "note-3"),
        ], now=3_100)

        self.assertTrue(result["ok"])
        self.assertEqual(result["notes_sent"], 2)
        self.assertEqual([item[0]["note_id"] for item in self.notifier.notes], ["note-2", "note-3"])
        self.assertEqual([item[0]["comment_id"] for item in self.notifier.comments], ["comment-2", "comment-3"])
        self.assertFalse(self.db.was_xhs_note_recorded("note-old", "target-user"))
        self.assertFalse(self.db.was_xhs_comment_recorded("comment-old", "target-user"))

    def test_new_note_is_delivered_while_unseen_older_notes_stay_silent(self):
        self.monitor.process_snapshot("target-user", [
            note("note-2", "11.20", published_at=1_795_072_007_000),
            note("note-1", "11.19", published_at=1_794_000_000_000),
        ], [])

        result = self.monitor.process_snapshot("target-user", [
            note("note-4", "新笔记", published_at=1_796_000_000_000),
            note("note-2", "11.20", published_at=1_795_072_007_000),
            note("note-3", "从未记录的旧笔记", published_at=1_794_500_000_000),
            note("note-1", "11.19", published_at=1_794_000_000_000),
        ], [
            author_comment("comment-old", "note-1"),
            author_comment("comment-new", "note-4", created_at=1_796_000_030_000),
        ], now=1_796_000_060.0)

        self.assertTrue(result["ok"])
        self.assertEqual([item[0]["note_id"] for item in self.notifier.notes], ["note-4"])
        self.assertEqual([item[0]["comment_id"] for item in self.notifier.comments], ["comment-new"])
        self.assertFalse(self.db.was_xhs_note_recorded("note-3", "target-user"))
        self.assertFalse(self.db.was_xhs_comment_recorded("comment-old", "target-user"))

    def test_unseen_history_outside_the_freshness_window_stays_silent(self):
        self.monitor.process_snapshot(
            "target-user", [note("note-2", "11.20", published_at=1_795_072_007_000)], [], now=1_796_000_000.0,
        )

        result = self.monitor.process_snapshot("target-user", [
            note("note-3", "新笔记", published_at=1_795_999_900_000),
            note("note-2", "11.20", published_at=1_795_072_007_000),
        ], [
            author_comment("comment-old", "note-2", created_at=1_795_143_400_000),
            author_comment("comment-new", "note-3", created_at=1_795_999_930_000),
        ], now=1_796_000_000.0)

        self.assertTrue(result["ok"])
        self.assertEqual([item[0]["note_id"] for item in self.notifier.notes], ["note-3"])
        self.assertEqual([item[0]["comment_id"] for item in self.notifier.comments], ["comment-new"])
        self.assertTrue(self.db.was_xhs_note_recorded("note-3", "target-user"))
        self.assertTrue(self.db.was_xhs_comment_recorded("comment-new", "target-user"))
        self.assertTrue(self.db.was_xhs_comment_recorded("comment-old", "target-user"))
        row = self.db.execute_query(
            "SELECT delivery_state FROM xhs_comments WHERE comment_id = ? AND user_id = ?",
            ("comment-old", "target-user"),
        )[0]
        self.assertEqual(row["delivery_state"], "baseline")

        self.monitor.process_snapshot("target-user", [
            note("note-3", "新笔记", published_at=1_795_999_900_000),
            note("note-2", "11.20", published_at=1_795_072_007_000),
        ], [author_comment("comment-old", "note-2", created_at=1_795_143_400_000)], now=1_796_000_060.0)
        self.assertEqual(len(self.notifier.notes), 1)
        self.assertEqual(len(self.notifier.comments), 1)

    def test_baseline_without_timestamp_is_reopened_once_when_recent_note_arrives(self):
        now = 1_796_000_000.0
        self.monitor.process_snapshot("target-user", [note("note-old", "旧笔记", published_at=1_000)], [], now=now)
        self.monitor.process_snapshot("target-user", [note("note-1", "", "", published_at=0)], [], now=now)
        row = self.db.execute_query(
            "SELECT delivery_state FROM xhs_notes WHERE note_id = ? AND user_id = ?",
            ("note-1", "target-user"),
        )[0]
        self.assertEqual(row["delivery_state"], "baseline")

        fresh_note = note("note-1", "12.21 一切汪汪队说了算", published_at=1_795_999_900_000)
        result = self.monitor.process_snapshot("target-user", [fresh_note], [], now=now)

        self.assertTrue(result["ok"])
        self.assertEqual(result["notes_sent"], 1)
        self.assertEqual(self.notifier.notes[0][0]["title"], "12.21 一切汪汪队说了算")
        row = self.db.execute_query(
            "SELECT delivery_state, note_data FROM xhs_notes WHERE note_id = ? AND user_id = ?",
            ("note-1", "target-user"),
        )[0]
        self.assertEqual(row["delivery_state"], "sent")
        self.assertEqual(json.loads(row["note_data"])["published_at"], 1_795_999_900_000)

        again = self.monitor.process_snapshot("target-user", [fresh_note], [], now=now)
        self.assertEqual(again["notes_sent"], 0)
        self.assertEqual(len(self.notifier.notes), 1)

    def test_baseline_without_timestamp_stays_silent_when_real_time_is_history(self):
        now = 1_796_000_000.0
        self.monitor.process_snapshot("target-user", [note("note-old", "旧笔记", published_at=1_000)], [], now=now)
        self.monitor.process_snapshot("target-user", [note("note-1", "", "", published_at=0)], [], now=now)

        result = self.monitor.process_snapshot(
            "target-user", [note("note-1", "两天前的笔记", published_at=1_795_000_000_000)], [], now=now,
        )

        self.assertTrue(result["ok"])
        self.assertEqual(result["notes_sent"], 0)
        self.assertEqual(self.notifier.notes, [])
        row = self.db.execute_query(
            "SELECT delivery_state FROM xhs_notes WHERE note_id = ? AND user_id = ?",
            ("note-1", "target-user"),
        )[0]
        self.assertEqual(row["delivery_state"], "baseline")

    def test_first_snapshot_baseline_with_timestamp_is_not_reopened(self):
        now = 1_796_000_000.0
        fresh_note = note("note-1", "刚发的", published_at=1_795_999_900_000)

        first = self.monitor.process_snapshot("target-user", [fresh_note], [], now=now)
        again = self.monitor.process_snapshot("target-user", [fresh_note], [], now=now + 60)

        self.assertTrue(first.get("baselined"))
        self.assertEqual(again["notes_sent"], 0)
        self.assertEqual(self.notifier.notes, [])

    def test_baseline_comment_without_timestamp_is_reopened_when_recent_comment_arrives(self):
        now = 1_796_000_000.0
        fresh_note = note("note-1", "最新", published_at=1_795_999_900_000)
        self.monitor.process_snapshot("target-user", [fresh_note], [], now=now)
        self.monitor.process_snapshot(
            "target-user", [fresh_note],
            [author_comment("comment-1", "note-1", "上午的评论", created_at=0)], now=now,
        )
        row = self.db.execute_query(
            "SELECT delivery_state FROM xhs_comments WHERE comment_id = ? AND user_id = ?",
            ("comment-1", "target-user"),
        )[0]
        self.assertEqual(row["delivery_state"], "baseline")

        result = self.monitor.process_snapshot(
            "target-user", [fresh_note],
            [author_comment("comment-1", "note-1", "上午的评论", created_at=1_795_999_930_000)], now=now,
        )

        self.assertTrue(result["ok"])
        self.assertEqual(result["comments_sent"], 1)
        self.assertEqual([item[0]["comment_id"] for item in self.notifier.comments], ["comment-1"])

    def test_empty_snapshot_does_not_complete_baseline(self):
        result = self.monitor.process_snapshot("target-user", [], [])

        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "empty_notes")
        self.assertFalse(self.db.get_xhs_account("target-user")["baseline_ready"])

    def test_current_snapshot_can_be_baselined_without_delivery(self):
        self.monitor.process_snapshot("target-user", [note()], [])

        result = self.monitor.baseline_current_snapshot(
            "target-user", [note("note-2", "最新笔记")], [author_comment("comment-2", "note-2")],
        )

        self.assertEqual(result, {"ok": True, "notes_baselined": 1, "comments_baselined": 1})
        self.assertEqual(self.notifier.notes, [])
        self.assertEqual(self.notifier.comments, [])
        self.assertTrue(self.db.was_xhs_note_recorded("note-2", "target-user"))
        self.assertTrue(self.db.was_xhs_comment_recorded("comment-2", "target-user"))

    def test_later_new_note_is_delivered_once(self):
        self.monitor.process_snapshot("target-user", [note()], [], now=2_100)

        result = self.monitor.process_snapshot("target-user", [note("note-2", "新笔记")], [], now=2_100)
        self.assertTrue(result["ok"])
        self.assertEqual(result["notes_sent"], 1)
        self.assertEqual(self.notifier.notes[0][0]["note_id"], "note-2")
        self.assertEqual(self.notifier.notes[0][1], "CC不吃香菇")

        self.monitor.process_snapshot("target-user", [note("note-2", "新笔记")], [], now=2_100)
        self.assertEqual(len(self.notifier.notes), 1)

    def test_existing_note_is_enriched_when_detail_body_arrives(self):
        self.monitor.process_snapshot("target-user", [note("note-1", "标题", "")], [])

        result = self.monitor.process_snapshot("target-user", [note("note-1", "标题", "详情正文")], [])

        self.assertTrue(result["ok"])
        stored = self.db.execute_query(
            "SELECT note_data FROM xhs_notes WHERE note_id = ? AND user_id = ?",
            ("note-1", "target-user"),
        )[0]["note_data"]
        self.assertEqual(json.loads(stored)["desc"], "详情正文")
        self.assertEqual(self.notifier.notes, [])

    def test_only_target_users_top_level_comment_is_delivered(self):
        self.monitor.process_snapshot("target-user", [note()], [], now=2_100)
        foreign_comment = author_comment("foreign")
        foreign_comment["user_id"] = "other-user"
        reply = author_comment("reply")
        reply["is_top_level"] = False

        result = self.monitor.process_snapshot(
            "target-user", [note()], [foreign_comment, reply, author_comment("comment-2")], now=2_100,
        )

        self.assertTrue(result["ok"])
        self.assertEqual(result["comments_sent"], 1)
        self.assertEqual([item[0]["comment_id"] for item in self.notifier.comments], ["comment-2"])
        self.assertFalse(self.db.was_xhs_comment_recorded("foreign", "target-user"))
        self.assertFalse(self.db.was_xhs_comment_recorded("reply", "target-user"))

    def test_failed_delivery_is_not_recorded_and_retries(self):
        self.monitor.process_snapshot("target-user", [note()], [], now=2_100)
        self.notifier.succeeds = False

        failed = self.monitor.process_snapshot("target-user", [note("note-2")], [], now=2_100)
        self.assertFalse(failed["ok"])
        self.assertFalse(self.db.was_xhs_note_recorded("note-2", "target-user"))

        self.notifier.succeeds = True
        retried = self.monitor.process_snapshot("target-user", [note("note-2")], [], now=2_100)
        self.assertTrue(retried["ok"])
        self.assertEqual(len(self.notifier.notes), 2)


class XhsNotificationFormatTest(unittest.TestCase):
    def test_note_keeps_xhs_content_and_cover_on_bark(self):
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

        self.assertTrue(sender.send_xhs_note(note("n1", "标题", "正文"), "CC不吃香菇"))
        args, kwargs = bark.calls[0]
        self.assertIn("发布时间：", args[1])
        self.assertIn("标题\n发布时间：", args[1])
        self.assertIn("正文", args[1])
        self.assertTrue(args[1].endswith("原文: https://www.xiaohongshu.com/explore/n1"))
        self.assertEqual(kwargs["image_url"], "https://image.example/note.jpg")
        self.assertNotIn("url", kwargs)

    def test_author_comment_identifies_the_parent_note(self):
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

        self.assertTrue(sender.send_xhs_author_comment(author_comment("c1", "n1", "回复内容"), "CC不吃香菇"))
        args, kwargs = bark.calls[0]
        self.assertIn("评论时间：", args[1])
        self.assertIn("回复内容", args[1])
        self.assertIn("笔记：一篇笔记", args[1])
        self.assertTrue(args[1].endswith("原文: https://www.xiaohongshu.com/explore/n1"))
        self.assertNotIn("url", kwargs)


class XhsExtensionCollectorTest(unittest.TestCase):
    def test_due_job_contains_only_public_account_identity(self):
        from xhs_monitor import XhsExtensionCollector

        db_file = tempfile.NamedTemporaryFile(suffix=".db")
        self.addCleanup(db_file.close)
        db = DatabaseManager(db_file.name)
        db.add_xhs_account("target-user", "27760762734", "CC不吃香菇", "https://xhslink.cn/o/example", 30)
        collector = XhsExtensionCollector(db, Mock())

        jobs = collector.get_jobs(now=1_000)

        self.assertEqual(jobs, [{
            "user_id": "target-user",
            "account_name": "CC不吃香菇",
            "profile_url": "https://xhslink.cn/o/example",
        }])
        self.assertNotIn("red_id", jobs[0])

    def test_snapshot_is_delegated_without_browser_session_data(self):
        from xhs_monitor import XhsExtensionCollector

        monitor = Mock()
        monitor.process_snapshot.return_value = {"ok": True, "notes_sent": 1, "comments_sent": 1}
        collector = XhsExtensionCollector(Mock(), monitor)

        result = collector.submit_snapshot({
            "user_id": "target-user",
            "notes": [note()],
            "comments": [author_comment()],
        })

        self.assertEqual(result["notes_sent"], 1)
        monitor.process_snapshot.assert_called_once_with("target-user", [note()], [author_comment()])

    def test_status_keeps_only_safe_collection_diagnostics(self):
        from xhs_monitor import XhsExtensionCollector

        collector = XhsExtensionCollector(Mock(), Mock())
        collector.submit_status({
            "state": "profile_collected",
            "note_count": 0,
            "comment_count": 0,
            "url": "https://www.xiaohongshu.com/?xsec_token=must-not-persist",
        })

        self.assertEqual(collector.get_status(), {
            "state": "profile_collected",
            "note_count": 0,
            "comment_count": 0,
        })

    def test_status_keeps_profile_source_counts_without_url(self):
        from xhs_monitor import XhsExtensionCollector

        collector = XhsExtensionCollector(Mock(), Mock())
        collector.submit_status({
            "state": "profile_collected",
            "note_count": 0,
            "response_note_count": 12,
            "dom_note_count": 3,
            "url": "https://www.xiaohongshu.com/?xsec_token=must-not-persist",
        })

        status = collector.get_status()
        self.assertEqual(status["response_note_count"], 12)
        self.assertEqual(status["dom_note_count"], 3)
        self.assertNotIn("url", status)

    def test_later_snapshot_status_keeps_last_profile_source_counts(self):
        from xhs_monitor import XhsExtensionCollector

        collector = XhsExtensionCollector(Mock(), Mock())
        collector.submit_status({
            "state": "profile_collected",
            "note_count": 2,
            "response_note_count": 2,
            "dom_note_count": 0,
        })
        collector.submit_status({"state": "snapshot_collected", "note_count": 2, "comment_count": 0})

        status = collector.get_status()
        self.assertEqual(status["state"], "snapshot_collected")
        self.assertEqual(status["response_note_count"], 2)
        self.assertEqual(status["dom_note_count"], 0)


class XhsCliTest(unittest.TestCase):
    def test_xhs_source_is_forwarded_to_its_cli(self):
        from unittest.mock import patch

        with patch("openwatch.xhs_monitor.main", return_value=0) as command:
            result = openwatch.main(["xhs", "list"])

        self.assertEqual(result, 0)
        command.assert_called_once_with(["list"])

    def test_probe_reads_the_existing_account_without_starting_extension_server(self):
        import xhs_monitor
        import os
        import tempfile
        from unittest.mock import patch

        with tempfile.NamedTemporaryFile(delete=False) as file:
            database_path = file.name
        try:
            db = DatabaseManager(database_path)
            db.add_xhs_account("target-user", "27760762734", "CC不吃香菇", "https://xhslink.cn/o/example", 30)
            probe_result = {"notes": [{"desc": "正文一"}, {"desc": "正文二"}], "comments": [], "comment_pages_checked": 2}
            with patch("xhs_monitor.DatabaseManager", return_value=db), patch(
                "xhs_monitor.XhsCdpCollector.collect_latest_two", return_value=probe_result,
            ) as collect:
                self.assertEqual(xhs_monitor.main(["probe", "--user-id", "target-user"]), 0)
            collect.assert_called_once()
        finally:
            os.unlink(database_path)


class XhsCdpPollingServiceTest(unittest.TestCase):
    def test_due_poll_forwards_two_details_and_only_author_top_level_comments(self):
        from xhs_monitor import XhsCdpPollingService

        class Database:
            def __init__(self):
                self.config = {}

            def get_xhs_accounts(self):
                return [{"user_id": "target-user", "interval_seconds": 30}]

            def get_config(self, key):
                return self.config.get(key, "")

            def delete_config(self, key):
                self.config.pop(key, None)
                return True

        class Collector:
            async def collect_latest_two(self, _account):
                return {
                    "notes": [{"note_id": "n1", "desc": "正文一"}, {"note_id": "n2", "desc": "正文二"}],
                    "comments": [{"comment_id": "c1", "note_id": "n1", "user_id": "target-user", "is_top_level": True}],
                }

        monitor = Mock()
        monitor.process_snapshot.return_value = {"ok": True, "notes_sent": 1, "comments_sent": 1}
        service = XhsCdpPollingService(Database(), monitor, Collector())

        self.assertEqual(service.run_due_once(now=100), [{
            "user_id": "target-user", "ok": True, "notes": 2, "author_top_level_comments": 1,
            "notes_sent": 1, "comments_sent": 1,
        }])
        monitor.process_snapshot.assert_called_once()
        self.assertEqual(service.run_due_once(now=110), [])

    def test_login_problem_alerts_once_until_a_successful_collection_recovers(self):
        from xhs_monitor import XhsCdpPollingService

        db_file = tempfile.NamedTemporaryFile(suffix=".db")
        self.addCleanup(db_file.close)
        db = DatabaseManager(db_file.name)
        db.add_xhs_account("target-user", "", "CC不吃香菇", "https://xhslink.cn/o/example", 30)
        notifier = RecordingNotifier()
        monitor = XhsMonitor(db, notifier)

        class Collector:
            def __init__(self):
                self.outcomes = [
                    RuntimeError("xhs_login_session_expired"),
                    RuntimeError("xhs_login_session_expired"),
                    {"notes": [note()], "comments": []},
                    RuntimeError("xhs_login_session_expired"),
                ]

            async def collect_latest_two(self, _account):
                outcome = self.outcomes.pop(0)
                if isinstance(outcome, Exception):
                    raise outcome
                return outcome

        service = XhsCdpPollingService(db, monitor, Collector())
        self.assertFalse(service.run_due_once(now=100)[0]["ok"])
        self.assertEqual(notifier.login_alerts, ["CC不吃香菇"])
        self.assertFalse(service.run_due_once(now=130)[0]["ok"])
        self.assertEqual(notifier.login_alerts, ["CC不吃香菇"])
        self.assertTrue(service.run_due_once(now=160)[0]["ok"])
        self.assertFalse(service.run_due_once(now=190)[0]["ok"])
        self.assertEqual(notifier.login_alerts, ["CC不吃香菇", "CC不吃香菇"])

    def test_rate_limit_keeps_its_real_reason_and_uses_the_configured_minute_interval(self):
        from xhs_monitor import XhsCdpPollingService

        class Database:
            def get_xhs_accounts(self):
                return [{"user_id": "target-user", "interval_seconds": 60}]

            def get_config(self, _key):
                return ""

            def delete_config(self, _key):
                return True

        class Collector:
            async def collect_latest_two(self, _account):
                raise RuntimeError("xhs_http_461")

        monitor = Mock()
        service = XhsCdpPollingService(Database(), monitor, Collector())

        self.assertEqual(service.run_due_once(now=100), [{
            "user_id": "target-user", "ok": False, "reason": "xhs_http_461",
        }])
        self.assertEqual(service.run_due_once(now=159), [])
        monitor.notify_login_required.assert_not_called()


if __name__ == "__main__":
    unittest.main()
