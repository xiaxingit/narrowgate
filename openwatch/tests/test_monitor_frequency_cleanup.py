import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock

from database import DatabaseManager
from monitor import Monitor
from notification import MacOSChannel


class MonitorFrequencyCleanupTest(unittest.TestCase):
    def test_user_frequency_defaults_to_low_and_can_be_updated(self):
        with tempfile.NamedTemporaryFile(suffix=".db") as db_file:
            db = DatabaseManager(db_file.name)
            self.assertTrue(db.add_user("u1", "用户一"))

            user = db.get_user("u1")
            self.assertEqual(user["monitor_frequency"], "low")

            self.assertTrue(db.set_user_frequency("u1", "high"))
            user = db.get_user("u1")
            self.assertEqual(user["monitor_frequency"], "high")

    def test_due_users_respect_high_and_low_frequency(self):
        monitor = Monitor.__new__(Monitor)
        monitor._last_checked_by_user = {
            "high-user": 1_000.0,
            "low-user": 1_000.0,
        }
        users = [
            {"user_code": "high-user", "user_name": "高频", "monitor_frequency": "high"},
            {"user_code": "low-user", "user_name": "低频", "monitor_frequency": "low"},
        ]

        due_users = monitor._filter_due_users(users, now=1_031.0)

        self.assertEqual([user["user_code"] for user in due_users], ["high-user"])

    def test_macos_channel_cleans_old_notification_detail_files(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            config = Mock()
            config.get_macos_alert_mode.return_value = "notification"
            config.get_macos_sound.return_value = "Glass"
            config.get_notification_retention_days.return_value = 7
            channel = MacOSChannel(config, Mock())
            channel.notification_dir = Path(tmpdir)
            channel._last_cleanup_ts = 0

            old_file = Path(tmpdir) / "old.html"
            new_file = Path(tmpdir) / "new.html"
            old_file.write_text("old", encoding="utf-8")
            new_file.write_text("new", encoding="utf-8")
            old_ts = time.time() - 8 * 24 * 60 * 60
            os.utime(old_file, (old_ts, old_ts))

            removed = channel._cleanup_old_full_content(now=time.time())

            self.assertEqual(removed, 1)
            self.assertFalse(old_file.exists())
            self.assertTrue(new_file.exists())


if __name__ == "__main__":
    unittest.main()
