import json
import tempfile
import unittest
from unittest.mock import Mock

from database import DatabaseManager
from wechat_monitor import (
    WechatAuthError,
    WechatMPClient,
    WechatMonitor,
    WechatRateLimitError,
    flatten_articles,
    normalize_article,
)


def article(aid, title="文章标题", create_time=1_792_000_000, link=None):
    return {
        "aid": aid,
        "title": title,
        "digest": f"{title} 摘要",
        "create_time": create_time,
        "link": link or f"https://mp.weixin.qq.com/s?aid={aid}",
        "cover": "https://mmbiz.qpic.cn/cover.jpg",
    }


def article_payload(*articles):
    return {
        "base_resp": {"ret": 0, "err_msg": "ok"},
        "publish_page": json.dumps({
            "publish_list": [
                {"publish_info": json.dumps({"appmsgex": list(articles)})},
            ],
        }),
    }


class WechatArticleParserTest(unittest.TestCase):
    def test_flatten_articles_reads_all_articles_in_one_publish_message(self):
        articles = flatten_articles(article_payload(article("a1"), article("a2")))

        self.assertEqual([item["aid"] for item in articles], ["a1", "a2"])

    def test_normalize_article_uses_public_link_and_cover_for_existing_notifier(self):
        post = normalize_article(article("a1", "测试文章", create_time=1_792_000_000))

        self.assertEqual(post["info"]["id"], "a1")
        self.assertEqual(post["info"]["ctime"], 1_792_000_000_000)
        self.assertEqual(post["info"]["jump_url"], "https://mp.weixin.qq.com/s?aid=a1")
        self.assertEqual(post["title"]["content"], "测试文章")
        self.assertEqual(post["image"]["urls"], ["https://mmbiz.qpic.cn/cover.jpg"])


class FakeResponse:
    def __init__(self, status_code, payload):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload


class RecordingSession:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return self.response


class WechatMPClientTest(unittest.TestCase):
    def test_list_articles_calls_mp_endpoint_with_authenticated_cookie_and_token(self):
        session = RecordingSession(FakeResponse(200, article_payload(article("a1"))))
        client = WechatMPClient("foo=bar; baz=qux", "token-value", session=session)

        articles = client.list_articles("fake-id")

        self.assertEqual([item["aid"] for item in articles], ["a1"])
        url, kwargs = session.calls[0]
        self.assertEqual(url, "https://mp.weixin.qq.com/cgi-bin/appmsgpublish")
        self.assertEqual(kwargs["params"]["fakeid"], "fake-id")
        self.assertEqual(kwargs["params"]["token"], "token-value")
        self.assertEqual(kwargs["headers"]["Cookie"], "foo=bar; baz=qux")

    def test_expired_session_raises_a_clear_auth_error(self):
        session = RecordingSession(FakeResponse(200, {
            "base_resp": {"ret": 200003, "err_msg": "未登录或登录已过期"},
        }))
        client = WechatMPClient("foo=bar", "token-value", session=session)

        with self.assertRaises(WechatAuthError):
            client.list_articles("fake-id")

    def test_frequency_control_is_exposed_as_a_retryable_rate_limit_error(self):
        session = RecordingSession(FakeResponse(200, {
            "base_resp": {"ret": 200013, "err_msg": "freq control"},
        }))
        client = WechatMPClient("foo=bar", "token-value", session=session)

        with self.assertRaises(WechatRateLimitError):
            client.list_articles("fake-id")


class FakeClient:
    def __init__(self, articles):
        self.articles = articles

    def list_articles(self, _fakeid):
        return list(self.articles)


class RecordingNotifier:
    def __init__(self, succeeds=True):
        self.succeeds = succeeds
        self.sent = []

    def send(self, post, account_name):
        self.sent.append((post, account_name))
        return self.succeeds


class FakeConfig:
    def __init__(self):
        self.values = {}

    def get(self, key, default=""):
        return self.values.get(key, default)

    def set(self, key, value):
        self.values[key] = value
        return True


class WechatMonitorTest(unittest.TestCase):
    def setUp(self):
        self.db_file = tempfile.NamedTemporaryFile(suffix=".db")
        self.db = DatabaseManager(self.db_file.name)
        self.client = FakeClient([article("historical")])
        self.notifier = RecordingNotifier()
        self.monitor = WechatMonitor(self.db, self.notifier, self.client)

    def tearDown(self):
        self.db_file.close()

    def test_add_account_registers_without_fetching_to_avoid_back_to_back_mp_requests(self):
        self.assertTrue(self.monitor.add_account("fake-id", "浪浪早上好"))

        self.assertEqual(self.notifier.sent, [])
        self.assertFalse(self.db.was_wechat_article_recorded("fake-id", "historical"))
        self.assertIsNone(self.db.get_wechat_account("fake-id")["last_seen_aid"])

    def test_new_article_is_sent_once_after_baseline(self):
        self.assertTrue(self.monitor.add_account("fake-id", "浪浪早上好"))
        self.assertTrue(self.monitor.check_account("fake-id"))
        self.assertEqual(self.notifier.sent, [])
        self.client.articles = [article("new"), article("historical")]

        self.assertTrue(self.monitor.check_account("fake-id"))
        self.assertEqual([post[0]["info"]["id"] for post in self.notifier.sent], ["new"])
        self.assertTrue(self.db.was_wechat_article_sent("fake-id", "new"))

        self.assertTrue(self.monitor.check_account("fake-id"))
        self.assertEqual(len(self.notifier.sent), 1)

    def test_failed_delivery_is_retried_without_advancing_past_article(self):
        self.assertTrue(self.monitor.add_account("fake-id", "浪浪早上好"))
        self.assertTrue(self.monitor.check_account("fake-id"))
        self.client.articles = [article("new"), article("historical")]
        self.notifier.succeeds = False

        self.assertFalse(self.monitor.check_account("fake-id"))
        self.assertFalse(self.db.was_wechat_article_recorded("fake-id", "new"))

        self.notifier.succeeds = True
        self.assertTrue(self.monitor.check_account("fake-id"))
        self.assertEqual([post[0]["info"]["id"] for post in self.notifier.sent], ["new", "new"])
        self.assertTrue(self.db.was_wechat_article_sent("fake-id", "new"))

    def test_rate_limit_backoff_is_persisted_and_skips_due_requests(self):
        config = FakeConfig()
        monitor = WechatMonitor(self.db, self.notifier, self.client, config_manager=config)
        self.assertTrue(monitor.add_account("fake-id", "浪浪早上好"))
        self.client.list_articles = Mock()

        monitor._activate_rate_limit_backoff(now=1_000)

        self.assertEqual(monitor.check_due_accounts(now=1_001), 299)
        self.client.list_articles.assert_not_called()
        self.assertEqual(config.values["wechat_rate_limited_until"], "1300")


if __name__ == "__main__":
    unittest.main()
