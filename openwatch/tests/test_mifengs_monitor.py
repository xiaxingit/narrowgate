import tempfile
import unittest
import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock

from database import DatabaseManager
from mifengs_monitor import MifengsMonitor, normalize_record, select_latest_record


class MifengsParserTest(unittest.TestCase):
    def test_select_latest_record_excludes_pinned_record(self):
        payload = {
            "code": 0,
            "data": {
                "pinnedRecommendIdList": ["pinned-old"],
                "dataList": [
                    {
                        "docid": "pinned-old",
                        "timestamp": "100",
                        "recTitle": "旧置顶帖",
                        "title": "旧置顶正文",
                    },
                    {
                        "docid": "newest",
                        "timestamp": "200",
                        "recTitle": "新帖标题",
                        "title": "新帖正文",
                    },
                ],
            },
        }

        record = select_latest_record(payload)

        self.assertEqual(record["docid"], "newest")

    def test_select_latest_record_excludes_pinned_record_with_mixed_id_types(self):
        payload = {
            "code": 0,
            "data": {
                "pinnedRecommendIdList": ["42"],
                "dataList": [
                    {"docid": 42, "timestamp": "300", "title": "置顶"},
                    {"docid": "latest", "timestamp": "200", "title": "最新"},
                ],
            },
        }

        record = select_latest_record(payload)

        self.assertEqual(record["docid"], "latest")

    def test_normalize_record_builds_existing_notification_shape(self):
        record = {
            "docid": "newest",
            "timestamp": "1792980999000",
            "recTitle": "展示标题",
            "title": "完整正文",
            "images": ["https://img.mifengs.com/example.jpg"],
        }

        post = normalize_record(record, "487624097123534701")

        self.assertEqual(post["info"]["id"], "newest")
        self.assertEqual(post["info"]["ctime"], 1792980999000)
        self.assertEqual(post["abstract"]["content"], "完整正文")
        self.assertEqual(post["title"]["content"], "展示标题")
        self.assertEqual(
            post["info"]["jump_url"],
            "https://m.mifengs.com/profile/487624097123534701.html",
        )
        self.assertEqual(post["image"]["urls"], ["https://img.mifengs.com/example.jpg"])


class FakeResponse:
    def __init__(self, status_code, payload=None):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload


class FakeSession:
    def __init__(self, response):
        self.response = response

    def get(self, _url, **_kwargs):
        return self.response


class RecordingNotifier:
    def __init__(self):
        self.sent = []

    def send(self, post, user_name):
        self.sent.append((post, user_name))
        return True


class FailIfCalledSession:
    def get(self, _url, **_kwargs):
        raise AssertionError("无效用户 ID 不应请求远端接口")


class FailingMarkDatabase(DatabaseManager):
    def mark_mifengs_post_sent(self, _docid, _user_id):
        return False


def mifengs_payload(docid="latest", timestamp="200"):
    return {
        "code": 0,
        "data": {
            "pinnedRecommendIdList": [],
            "dataList": [
                {
                    "docid": docid,
                    "timestamp": timestamp,
                    "recTitle": f"{docid} 标题",
                    "title": f"{docid} 正文",
                    "images": [],
                }
            ],
        },
    }


class MifengsMonitorTest(unittest.TestCase):
    def setUp(self):
        self.db_file = tempfile.NamedTemporaryFile(suffix=".db")
        self.db = DatabaseManager(self.db_file.name)
        self.notifier = RecordingNotifier()
        self.session = FakeSession(FakeResponse(200, mifengs_payload()))
        self.monitor = MifengsMonitor(self.db, self.notifier, self.session)

    def tearDown(self):
        self.db_file.close()

    def test_first_add_sets_baseline_without_sending_history(self):
        self.assertTrue(self.monitor.add_user("1001", "用户一"))

        user = self.db.get_mifengs_user("1001")
        self.assertEqual(user["last_seen_docid"], "latest")
        self.assertEqual(self.notifier.sent, [])

        self.assertTrue(self.monitor.check_user("1001"))
        self.assertEqual(self.notifier.sent, [])

    def test_new_docid_sends_once_and_records_delivery(self):
        self.monitor.add_user("1001", "用户一")
        self.session.response = FakeResponse(200, mifengs_payload("new-post", "300"))

        self.assertTrue(self.monitor.check_user("1001"))

        self.assertEqual(len(self.notifier.sent), 1)
        self.assertEqual(self.notifier.sent[0][0]["info"]["id"], "new-post")
        self.assertTrue(self.db.was_mifengs_post_sent("new-post", "1001"))
        self.assertTrue(self.monitor.check_user("1001"))
        self.assertEqual(len(self.notifier.sent), 1)

    def test_failed_response_preserves_last_seen_docid(self):
        self.monitor.add_user("1001", "用户一")
        self.session.response = FakeResponse(503)

        self.assertFalse(self.monitor.check_user("1001"))

        self.assertEqual(self.db.get_mifengs_user("1001")["last_seen_docid"], "latest")

    def test_same_docid_is_tracked_independently_per_user(self):
        self.assertTrue(self.db.add_mifengs_user("1001", "用户一"))
        self.assertTrue(self.db.add_mifengs_user("1002", "用户二"))
        self.assertTrue(self.db.record_mifengs_post("same", "1001", "用户一", "{}"))
        self.assertTrue(self.db.record_mifengs_post("same", "1002", "用户二", "{}"))

        self.assertTrue(self.db.was_mifengs_post_sent("same", "1001"))
        self.assertTrue(self.db.was_mifengs_post_sent("same", "1002"))

    def test_invalid_profile_url_is_not_requested_or_saved_as_user_id(self):
        monitor = MifengsMonitor(self.db, self.notifier, FailIfCalledSession())

        self.assertFalse(monitor.add_user("https://m.mifengs.com/profile/123.html?spstoken=value"))
        self.assertIsNone(self.db.get_mifengs_user("https://m.mifengs.com/profile/123.html?spstoken=value"))

    def test_claim_is_unique_for_each_user_and_docid(self):
        self.assertTrue(self.db.add_mifengs_user("1001", "用户一"))
        self.assertTrue(self.db.claim_mifengs_post("same", "1001", "用户一", "{}"))
        self.assertFalse(self.db.claim_mifengs_post("same", "1001", "用户一", "{}"))
        self.assertTrue(self.db.claim_mifengs_post("same", "1002", "用户二", "{}"))

    def test_successful_notification_is_not_retried_when_marking_sent_fails(self):
        with tempfile.NamedTemporaryFile(suffix=".db") as db_file:
            db = FailingMarkDatabase(db_file.name)
            notifier = RecordingNotifier()
            session = FakeSession(FakeResponse(200, mifengs_payload()))
            monitor = MifengsMonitor(db, notifier, session)
            self.assertTrue(monitor.add_user("1001", "用户一"))
            session.response = FakeResponse(200, mifengs_payload("new-post", "300"))

            self.assertFalse(monitor.check_user("1001"))
            self.assertEqual(len(notifier.sent), 1)
            self.assertTrue(monitor.check_user("1001"))
            self.assertEqual(len(notifier.sent), 1)

    def test_due_checks_honor_each_users_interval(self):
        self.assertTrue(self.db.add_mifengs_user("1001", "高频账号", interval_seconds=30))
        self.assertTrue(self.db.add_mifengs_user("1002", "低频账号", interval_seconds=120))
        self.monitor.check_user = Mock(return_value=True)

        self.assertEqual(self.monitor.check_due_users(now=1000), 30)
        self.assertEqual(self.monitor.check_user.call_args_list[0].args, ("1001",))
        self.assertEqual(self.monitor.check_user.call_args_list[1].args, ("1002",))

        self.monitor.check_user.reset_mock()
        self.assertEqual(self.monitor.check_due_users(now=1030), 30)
        self.monitor.check_user.assert_called_once_with("1001")

    def test_mifengs_user_interval_can_be_updated(self):
        self.assertTrue(self.db.add_mifengs_user("1001", "用户一", interval_seconds=120))

        self.assertTrue(self.db.set_mifengs_user_interval("1001", 30))

        self.assertEqual(self.db.get_mifengs_user("1001")["interval_seconds"], 30)


class OpenWatchCliTest(unittest.TestCase):
    ROOT = Path(__file__).resolve().parents[1]

    def run_openwatch(self, *args):
        return subprocess.run(
            [sys.executable, str(self.ROOT / "openwatch.py"), *args],
            cwd=self.ROOT,
            text=True,
            capture_output=True,
            check=False,
        )

    def test_top_level_help_lists_supported_sources(self):
        result = self.run_openwatch("--help")

        self.assertEqual(result.returncode, 0)
        self.assertIn("OpenWatch", result.stdout)
        self.assertIn("ths", result.stdout)
        self.assertIn("mifengs", result.stdout)
        self.assertIn("wechat", result.stdout)

    def test_mifengs_help_is_forwarded_to_platform_cli(self):
        result = self.run_openwatch("mifengs", "--help")

        self.assertEqual(result.returncode, 0)
        self.assertIn("OpenWatch 网易小蜜蜂", result.stdout)

    def test_wechat_help_is_forwarded_to_platform_cli(self):
        result = self.run_openwatch("wechat", "--help")

        self.assertEqual(result.returncode, 0)
        self.assertIn("OpenWatch 微信公众号直连监控", result.stdout)


if __name__ == "__main__":
    unittest.main()
