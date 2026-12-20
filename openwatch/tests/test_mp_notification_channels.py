import unittest
from unittest.mock import Mock

from mp_monitor import MPMonitor


class FakeConfig:
    def __init__(self, channels):
        self.channels = channels

    def get_notification_channels(self):
        return self.channels


class MPNotificationChannelTest(unittest.TestCase):
    def test_bark_is_a_supported_mp_notification_channel(self):
        monitor = MPMonitor.__new__(MPMonitor)
        monitor.config = FakeConfig("bark")
        monitor._log = Mock()

        channels = monitor._build_channels()

        self.assertEqual([channel.name for channel in channels], ["bark"])


if __name__ == "__main__":
    unittest.main()
