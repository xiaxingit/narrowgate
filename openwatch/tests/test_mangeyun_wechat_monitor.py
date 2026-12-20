import json
import tempfile
import unittest
from datetime import datetime
from unittest.mock import patch
from unittest.mock import Mock
from zoneinfo import ZoneInfo

from database import DatabaseManager
from mangeyun_wechat_monitor import MangeyunAPIError, MangeyunWechatClient, MangeyunWechatMonitor
import openwatch


def event(event_id="event-1", title="新文章"):
    return {
        "id": event_id,
        "subscriptionId": "subscription-1",
        "biz": "biz-1",
        "accountName": "浪浪主升",
        "group": {
            "id": "article:2247481234:1",
            "title": title,
            "url": "https://mp.weixin.qq.com/s/example",
            "contentType": "article",
            "totalCount": 1,
            "groupAt": "2026-10-26T09:00:00Z",
        },
        "digest": "文章摘要",
        "digestStatus": "disabled",
        "createdAt": "2026-10-26T09:01:00Z",
    }


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload
        self.status_code = 200

    def json(self):
        return self.payload


class RecordingSession:
    def __init__(self, payload):
        self.payload = payload
        self.calls = []

    def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return FakeResponse(self.payload)


class RecordingNotifier:
    def __init__(self, succeeds=True):
        self.succeeds = succeeds
        self.sent = []

    def send(self, post, account_name):
        self.sent.append((post, account_name))
        return self.succeeds


class BarkAwareNotifier(RecordingNotifier):
    def __init__(self, bark_succeeds=True):
        super().__init__(succeeds=True)
        self.bark_succeeds = bark_succeeds

    def send_bark(self, post, account_name):
        self.sent.append((post, account_name))
        return self.bark_succeeds


class MangeyunWechatClientTest(unittest.TestCase):
    def test_list_events_posts_authenticated_contract_request(self):
        session = RecordingSession({"code": "OK", "data": {"items": [event()]}})

        events = MangeyunWechatClient("api-key", session=session).list_events("subscription-1")

        self.assertEqual([item["id"] for item in events], ["event-1"])
        url, kwargs = session.calls[0]
        self.assertEqual(url, "https://api.we-media.cn/openapi/wechat-publication-alerts-api/monitor")
        self.assertEqual(kwargs["headers"]["X-API-Key"], "api-key")
        self.assertEqual(kwargs["json"], {
            "action": "events", "subscriptionId": "subscription-1", "page": 1, "pageSize": 100, "unreadOnly": False,
        })

    def test_list_events_rejects_non_ok_api_reply(self):
        session = RecordingSession({"code": "ERROR", "data": {"items": []}})

        with self.assertRaises(MangeyunAPIError):
            MangeyunWechatClient("api-key", session=session).list_events("subscription-1")


class MangeyunWechatMonitorTest(unittest.TestCase):
    def setUp(self):
        self.db_file = tempfile.NamedTemporaryFile(suffix=".db")
        self.db = DatabaseManager(self.db_file.name)
        self.notifier = RecordingNotifier()
        self.client = MangeyunWechatClient("api-key", session=RecordingSession({"code": "OK", "data": {"items": [event()]}}))
        self.monitor = MangeyunWechatMonitor(self.db, self.notifier, self.client)
        self.assertTrue(self.monitor.add_account("subscription-1", "biz-1", "浪浪主升"))

    def tearDown(self):
        self.db_file.close()

    def test_event_is_sent_once_using_event_id(self):
        self.assertTrue(self.monitor.check_account("subscription-1"))
        self.assertTrue(self.monitor.check_account("subscription-1"))

        self.assertEqual(len(self.notifier.sent), 1)
        self.assertEqual(self.notifier.sent[0][0]["info"]["id"], "event-1")
        self.assertTrue(self.db.was_mangeyun_wechat_event_sent("subscription-1", "event-1"))

    def test_failed_bark_delivery_is_retried(self):
        self.notifier.succeeds = False
        self.assertFalse(self.monitor.check_account("subscription-1"))
        self.assertFalse(self.db.was_mangeyun_wechat_event_recorded("subscription-1", "event-1"))

        self.notifier.succeeds = True
        self.assertTrue(self.monitor.check_account("subscription-1"))
        self.assertEqual(len(self.notifier.sent), 2)
        self.assertTrue(self.db.was_mangeyun_wechat_event_sent("subscription-1", "event-1"))

    def test_api_failure_keeps_event_unrecorded(self):
        self.client.session.payload = {"code": "ERROR", "data": {"items": [event()]}}

        self.assertFalse(self.monitor.check_account("subscription-1"))
        self.assertFalse(self.db.was_mangeyun_wechat_event_recorded("subscription-1", "event-1"))

    def test_bark_failure_is_not_masked_by_another_notification_channel(self):
        notifier = BarkAwareNotifier(bark_succeeds=False)
        monitor = MangeyunWechatMonitor(self.db, notifier, self.client)

        self.assertFalse(monitor.check_account("subscription-1"))
        self.assertFalse(self.db.was_mangeyun_wechat_event_recorded("subscription-1", "event-1"))

    def test_stale_pending_event_is_reclaimed_after_process_interruption(self):
        self.assertTrue(self.db.claim_mangeyun_wechat_event("subscription-1", "event-1", json.dumps(event())))
        self.db.execute_update(
            "UPDATE mangeyun_wechat_events SET claimed_at = datetime('now', '-11 minutes') WHERE subscription_id = ? AND event_id = ?",
            ("subscription-1", "event-1"),
        )

        self.assertTrue(self.monitor.check_account("subscription-1"))
        self.assertTrue(self.db.was_mangeyun_wechat_event_sent("subscription-1", "event-1"))

    def test_due_checks_honor_each_account_interval(self):
        self.assertTrue(self.monitor.add_account("subscription-2", "biz-2", "第二个账号", interval_seconds=60))
        self.monitor.check_account = Mock(return_value=True)

        market_open = datetime(2026, 1, 5, 9, 27, tzinfo=ZoneInfo("Asia/Shanghai"))
        self.assertEqual(self.monitor.check_due_accounts(now=1_000, current_time=market_open), 60)
        self.assertEqual(self.monitor.check_account.call_count, 2)
        self.assertEqual(self.monitor.check_due_accounts(now=1_061, current_time=market_open), 60)
        self.assertEqual(self.monitor.check_account.call_count, 3)

    def test_due_checks_only_call_provider_in_weekday_monitoring_window(self):
        self.monitor.check_account = Mock(return_value=True)
        zone = ZoneInfo("Asia/Shanghai")

        self.assertEqual(
            self.monitor.check_due_accounts(now=1_000, current_time=datetime(2026, 1, 5, 9, 26, 59, tzinfo=zone)),
            300,
        )
        self.monitor.check_account.assert_not_called()

        self.assertEqual(
            self.monitor.check_due_accounts(now=1_000, current_time=datetime(2026, 1, 5, 9, 27, tzinfo=zone)),
            300,
        )
        self.monitor.check_account.assert_called_once_with("subscription-1")

        self.assertEqual(
            self.monitor.check_due_accounts(now=1_300, current_time=datetime(2026, 1, 5, 9, 30, tzinfo=zone)),
            300,
        )
        self.assertEqual(self.monitor.check_account.call_count, 2)

        self.assertEqual(
            self.monitor.check_due_accounts(now=1_600, current_time=datetime(2026, 1, 5, 9, 30, 1, tzinfo=zone)),
            300,
        )
        self.assertEqual(self.monitor.check_account.call_count, 2)


class OpenWatchCliTest(unittest.TestCase):
    def test_mangeyun_wechat_source_is_forwarded_to_provider_cli(self):
        with patch("openwatch.mangeyun_wechat_monitor.main", return_value=0) as command:
            result = openwatch.main(["mangeyun-wechat", "list"])

        self.assertEqual(result, 0)
        command.assert_called_once_with(["list"])


if __name__ == "__main__":
    unittest.main()
