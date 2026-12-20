import unittest
from unittest.mock import Mock, patch

from monitor import Monitor


class MonitorCookieStatusTest(unittest.TestCase):
    def make_monitor(self):
        monitor = Monitor.__new__(Monitor)
        monitor.cookies = {"v": "cookie-v"}
        monitor.headers = {"hexin-v": "cookie-v"}
        monitor.api_base = "https://t.10jqka.com.cn/user_center/open/api"
        monitor.cookie_expired = False
        monitor.rate_limited = False
        monitor.config = Mock()
        monitor.config.get.return_value = "false"
        monitor.log_print = Mock()
        return monitor

    def response(self, status_code, payload=None, text=""):
        response = Mock()
        response.status_code = status_code
        response.text = text
        if payload is not None:
            response.json.return_value = payload
        else:
            response.json.side_effect = ValueError("no json")
        return response

    @patch("monitor.requests.get")
    def test_detail_nginx_forbidden_does_not_mark_cookie_expired(self, mock_get):
        monitor = self.make_monitor()
        mock_get.return_value = self.response(403, text="<h1>Nginx forbidden.</h1>")

        self.assertIsNone(monitor.get_post_detail("abc123"))

        self.assertFalse(monitor.cookie_expired)
        self.assertFalse(monitor.rate_limited)

    @patch("monitor.requests.post")
    def test_main_nginx_forbidden_marks_rate_limited_not_cookie_expired(self, mock_post):
        monitor = self.make_monitor()
        monitor._get_contents_via_chrome = Mock(return_value=None)
        mock_post.return_value = self.response(403, text="<h1>Nginx forbidden.</h1>")

        self.assertIsNone(monitor.get_latest_post("user-code"))

        self.assertFalse(monitor.cookie_expired)
        self.assertTrue(monitor.rate_limited)

    @patch("monitor.requests.post")
    def test_main_nginx_forbidden_does_not_use_chrome_fallback_by_default(self, mock_post):
        monitor = self.make_monitor()
        fallback_post = {"info": {"id": "post-1"}, "abstract": {"content": "浏览器内容"}}
        monitor._get_contents_via_chrome = Mock(return_value=[fallback_post])
        mock_post.return_value = self.response(403, text="<h1>Nginx forbidden.</h1>")

        self.assertIsNone(monitor.get_latest_post("user-code"))

        monitor._get_contents_via_chrome.assert_not_called()
        self.assertFalse(monitor.cookie_expired)
        self.assertTrue(monitor.rate_limited)

    @patch("monitor.requests.post")
    def test_main_nginx_forbidden_uses_chrome_fallback_only_when_enabled(self, mock_post):
        monitor = self.make_monitor()
        monitor.config.get.side_effect = lambda key, default="": "true" if key == "chrome_fallback_enabled" else default
        fallback_post = {"info": {"id": "post-1"}, "abstract": {"content": "浏览器内容"}}
        monitor._get_contents_via_chrome = Mock(return_value=[fallback_post])
        mock_post.return_value = self.response(403, text="<h1>Nginx forbidden.</h1>")

        self.assertEqual(monitor.get_latest_post("user-code"), fallback_post)

        monitor._get_contents_via_chrome.assert_called_once_with("user-code")
        self.assertFalse(monitor.cookie_expired)
        self.assertFalse(monitor.rate_limited)

    def test_check_user_treats_rate_limit_as_failure(self):
        monitor = self.make_monitor()
        monitor.db = Mock()
        monitor.db.get_user.return_value = {
            "user_code": "user-code",
            "user_name": "用户",
            "last_seen_post_id": None,
            "last_sent_post_id": None,
        }

        def fail_with_rate_limit(user_code, **kwargs):
            monitor.rate_limited = True
            return None

        monitor.get_latest_post = Mock(side_effect=fail_with_rate_limit)

        self.assertFalse(monitor.check_user("user-code", "用户"))

    def test_check_user_fetches_latest_without_detail_when_no_new_post(self):
        monitor = self.make_monitor()
        monitor.db = Mock()
        monitor.db.get_user.return_value = {
            "user_code": "user-code",
            "user_name": "用户",
            "last_seen_post_id": "post-1",
            "last_sent_post_id": "post-1",
        }
        monitor.get_latest_post = Mock(return_value={"info": {"id": "post-1"}})

        self.assertTrue(monitor.check_user("user-code", "用户"))

        monitor.get_latest_post.assert_called_once_with("user-code", include_detail=False)


if __name__ == "__main__":
    unittest.main()
