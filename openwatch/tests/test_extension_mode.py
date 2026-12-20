import unittest
from unittest.mock import Mock, patch

from ths_monitor import THSMonitorV2


class ExtensionModeTest(unittest.TestCase):
    def test_continuous_monitor_extension_mode_starts_bridge_without_polling_ths(self):
        app = THSMonitorV2.__new__(THSMonitorV2)
        app.db = Mock()
        app.monitor = Mock()
        app.running = False
        app._log = Mock()
        app.config = Mock()
        app.config.get.side_effect = lambda key, default="": "extension" if key == "collector_mode" else default

        def stop_after_first_sleep(_seconds):
            app.running = False

        with patch("ths_monitor.ExtensionCollector") as mock_collector, \
                patch("ths_monitor.ExtensionBridgeServer") as mock_server, \
                patch("ths_monitor.time.sleep", side_effect=stop_after_first_sleep):
            app.run_continuous_monitor()

        mock_collector.assert_called_once_with(app.db, app.monitor, log=app._log)
        mock_server.assert_called_once()
        mock_server.return_value.start.assert_called_once()
        mock_server.return_value.stop.assert_called_once()
        app.monitor.check_all_users.assert_not_called()


if __name__ == "__main__":
    unittest.main()
