import unittest
from unittest.mock import Mock, patch

from cookie_manager import CookieManager


class CookieManagerTest(unittest.TestCase):
    def test_fetch_and_update_uses_direct_chrome_cookies_before_headless_browser(self):
        config = Mock()
        manager = CookieManager(config)
        manager.read_chrome_cookies = Mock(return_value={"v": "direct-v", "v_c": "direct-vc"})
        manager.validate_cookies = Mock(return_value=True)
        manager.update_cookies = Mock(return_value=True)
        manager.get_cookies_from_browser = Mock()

        self.assertTrue(manager.fetch_and_update_cookies())

        manager.read_chrome_cookies.assert_called_once()
        manager.get_cookies_from_browser.assert_not_called()
        manager.update_cookies.assert_called_once_with({"v": "direct-v", "v_c": "direct-vc"})

    def test_fetch_and_update_falls_back_to_headless_when_direct_cookies_invalid(self):
        config = Mock()
        config.get.return_value = "true"
        manager = CookieManager(config)
        manager.read_chrome_cookies = Mock(return_value={"v": "old-v", "v_c": "old-vc"})
        manager.get_cookies_from_browser = Mock(return_value={"v": "new-v", "v_c": "new-vc"})
        manager.validate_cookies = Mock(side_effect=[False, True])
        manager.update_cookies = Mock(return_value=True)

        self.assertTrue(manager.fetch_and_update_cookies())

        manager.get_cookies_from_browser.assert_called_once()
        manager.update_cookies.assert_called_once_with({"v": "new-v", "v_c": "new-vc"})

    def test_fetch_and_update_does_not_use_headless_by_default(self):
        config = Mock()
        config.get.return_value = "false"
        manager = CookieManager(config)
        manager.read_chrome_cookies = Mock(return_value={"v": "old-v", "v_c": "old-vc"})
        manager.validate_cookies = Mock(return_value=False)
        manager.get_cookies_from_browser = Mock()

        self.assertFalse(manager.fetch_and_update_cookies())

        manager.get_cookies_from_browser.assert_not_called()


if __name__ == "__main__":
    unittest.main()
