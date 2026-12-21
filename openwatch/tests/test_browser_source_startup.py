import pathlib
import unittest


ROOT = pathlib.Path(__file__).resolve().parents[1]


class BrowserSourceStartupTest(unittest.TestCase):
    def test_xhs_service_uses_extension_bridge_without_launching_an_isolated_chrome(self):
        script = (ROOT / "start_openwatch_xhs.sh").read_text(encoding="utf-8")

        self.assertNotIn("remote-debugging-port", script)
        self.assertNotIn("user-data-dir", script)
        self.assertIn("openwatch.py xhs bridge", script)

    def test_weibo_service_uses_extension_bridge_without_launching_an_isolated_chrome(self):
        script = (ROOT / "start_openwatch_weibo.sh").read_text(encoding="utf-8")

        self.assertNotIn("remote-debugging-port", script)
        self.assertNotIn("user-data-dir", script)
        self.assertIn("openwatch.py weibo bridge", script)

    def test_douyin_service_uses_extension_bridge_without_launching_an_isolated_chrome(self):
        script = (ROOT / "start_openwatch_douyin.sh").read_text(encoding="utf-8")

        self.assertNotIn("remote-debugging-port", script)
        self.assertNotIn("user-data-dir", script)
        self.assertIn("openwatch.py douyin bridge", script)
        self.assertIn(".venv/bin/python3", script)
