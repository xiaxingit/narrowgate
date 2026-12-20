import unittest
from unittest.mock import Mock, patch

from ths_monitor import BASE_DIR, THSMonitorV2
from monitor import Monitor


class RateLimitBackoffTest(unittest.TestCase):
    def make_app(self):
        app = THSMonitorV2.__new__(THSMonitorV2)
        app.db = Mock()
        app.config = Mock()
        app.config.get_check_interval.return_value = 20
        app.config.get_rate_limit_backoff_seconds.return_value = 300
        app.cookie_manager = Mock()
        app.monitor = Mock()
        app.running = True
        app.ALERT_THRESHOLD = 3
        app._cookie_fail_count = 0
        app._cookie_alerted = False
        app._rate_limit_fail_count = 0
        app._rate_limit_alerted = False
        app._rate_limit_cookie_refresh_attempted = False
        app._exception_fail_count = 0
        app._exception_alerted = False
        app._log = Mock()
        app.handle_cookie_expiry = Mock()
        app.handle_rate_limit = Mock()
        app.send_alert = Mock()
        return app

    @patch("ths_monitor.NotificationSender")
    def test_run_test_stops_after_rate_limit(self, mock_sender):
        app = self.make_app()
        app.db.get_all_users.return_value = [
            {"user_code": "u1", "user_name": "用户一"},
            {"user_code": "u2", "user_name": "用户二"},
        ]

        def fail_with_rate_limit(user_code):
            app.monitor.rate_limited = True
            return None

        app.monitor.rate_limited = False
        app.monitor.cookie_expired = False
        app.monitor.get_latest_post.side_effect = fail_with_rate_limit

        app.run_test()

        app.monitor.get_latest_post.assert_called_once_with("u1")
        mock_sender.return_value.send.assert_not_called()

    @patch("ths_monitor.time.sleep")
    def test_continuous_monitor_uses_backoff_after_rate_limit(self, mock_sleep):
        app = self.make_app()
        app.monitor.check_all_users.return_value = {
            "total": 1,
            "success": 0,
            "failed": 1,
            "cookie_expired": False,
            "rate_limited": True,
        }

        def stop_after_sleep(seconds):
            app.running = False

        mock_sleep.side_effect = stop_after_sleep

        app.run_continuous_monitor()

        app.handle_rate_limit.assert_called_once()
        mock_sleep.assert_called_once_with(300)

    @patch("ths_monitor.time.sleep")
    def test_continuous_monitor_alerts_and_refreshes_cookie_on_first_rate_limit(self, mock_sleep):
        app = self.make_app()
        app.handle_rate_limit = THSMonitorV2.handle_rate_limit.__get__(app, THSMonitorV2)
        app.monitor.check_all_users.return_value = {
            "total": 1,
            "success": 0,
            "failed": 1,
            "cookie_expired": False,
            "rate_limited": True,
        }
        app.cookie_manager.fetch_and_update_cookies.return_value = True

        def stop_after_sleep(seconds):
            app.running = False

        mock_sleep.side_effect = stop_after_sleep

        app.run_continuous_monitor()

        app.send_alert.assert_called_once()
        app.cookie_manager.fetch_and_update_cookies.assert_called_once()
        app.config.refresh.assert_called_once()

    def test_log_uses_absolute_log_path_and_flushes_stdout(self):
        app = self.make_app()
        app._log = THSMonitorV2._log.__get__(app, THSMonitorV2)
        app.config.get_log_path.return_value = "logs/test-monitor.log"

        with patch("sys.stdout.isatty", return_value=True), patch("builtins.print") as mock_print, patch("builtins.open", unittest.mock.mock_open()) as mock_file:
            app._log("测试日志")

        mock_print.assert_called_once()
        self.assertTrue(mock_print.call_args.kwargs.get("flush"))
        opened_path = str(mock_file.call_args.args[0])
        self.assertTrue(opened_path.startswith(str(BASE_DIR / "logs")))

    @patch("monitor.time.sleep")
    def test_check_all_users_pauses_between_users(self, mock_sleep):
        monitor = Monitor.__new__(Monitor)
        monitor.db = Mock()
        monitor.config = Mock()
        monitor.config.get_request_pause_seconds.return_value = 2
        monitor.log_print = Mock()
        monitor.cookie_expired = False
        monitor.rate_limited = False
        monitor._last_checked_by_user = {}
        monitor._filter_due_users = lambda users: users
        monitor.check_user = Mock(return_value=True)
        monitor.db.get_all_users.return_value = [
            {"user_code": "u1", "user_name": "用户一"},
            {"user_code": "u2", "user_name": "用户二"},
            {"user_code": "u3", "user_name": "用户三"},
        ]

        stats = monitor.check_all_users()

        self.assertEqual(stats["success"], 3)
        self.assertEqual(mock_sleep.call_args_list, [unittest.mock.call(2), unittest.mock.call(2)])


if __name__ == "__main__":
    unittest.main()
