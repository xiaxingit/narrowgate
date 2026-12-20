import json
import unittest
from unittest.mock import Mock, patch

from ths_monitor import THSMonitorV2


class SavedPostNotificationTest(unittest.TestCase):
    def test_run_saved_post_test_sends_latest_saved_post(self):
        app = THSMonitorV2.__new__(THSMonitorV2)
        app._log = Mock()
        app.db = Mock()
        app.config = Mock()
        app.db.execute_query.return_value = [{
            "post_data": json.dumps({
                "info": {"id": "post-1", "ctime": 1, "jump_url": "https://example.com"},
                "abstract": {"content": "saved content"},
            }),
            "user_name": "测试用户",
        }]

        with patch("ths_monitor.NotificationSender") as sender_cls:
            sender_cls.return_value.send.return_value = True
            app.run_saved_post_test()

        sender_cls.return_value.send.assert_called_once()
        args, kwargs = sender_cls.return_value.send.call_args
        self.assertEqual(args[1], "测试用户")
        self.assertTrue(kwargs["is_test"])

    def test_run_saved_posts_test_sends_one_post_per_user(self):
        app = THSMonitorV2.__new__(THSMonitorV2)
        app._log = Mock()
        app.db = Mock()
        app.config = Mock()
        app.db.execute_query.return_value = [
            {
                "post_data": json.dumps({
                    "info": {"id": "post-1", "ctime": 1, "jump_url": "https://example.com/1"},
                    "abstract": {"content": "saved content 1"},
                }),
                "user_name": "用户一",
            },
            {
                "post_data": json.dumps({
                    "info": {"id": "post-2", "ctime": 1, "jump_url": "https://example.com/2"},
                    "abstract": {"content": "saved content 2"},
                }),
                "user_name": "用户二",
            },
        ]

        with patch("ths_monitor.NotificationSender") as sender_cls:
            sender_cls.return_value.send.return_value = True
            app.run_saved_posts_test()

        self.assertEqual(sender_cls.return_value.send.call_count, 2)


if __name__ == "__main__":
    unittest.main()
