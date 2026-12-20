import unittest
from unittest.mock import Mock

from wechat_session_bridge import WechatSessionUpdater


class FakeConfig:
    def __init__(self):
        self.values = {
            "wechat_extension_pairing_code": "pairing-code",
            "wechat_rate_limited_until": "12345",
        }

    def get(self, key, default=""):
        return self.values.get(key, default)

    def set(self, key, value):
        self.values[key] = value
        return True

    def set_wechat_mp_session(self, cookie, token):
        self.values["wechat_mp_cookie"] = cookie
        self.values["wechat_mp_token"] = token
        return True


class CachedConfig(FakeConfig):
    """模拟守护进程已启动、而配对码由另一个 CLI 进程随后写入数据库。"""

    def __init__(self):
        self.live_values = {"wechat_rate_limited_until": "12345"}
        self.values = dict(self.live_values)

    def refresh(self):
        self.values = dict(self.live_values)

    def set(self, key, value):
        self.live_values[key] = value
        self.values[key] = value
        return True

    def set_wechat_mp_session(self, cookie, token):
        self.live_values["wechat_mp_cookie"] = cookie
        self.live_values["wechat_mp_token"] = token
        self.values["wechat_mp_cookie"] = cookie
        self.values["wechat_mp_token"] = token
        return True


class WechatSessionUpdaterTest(unittest.TestCase):
    def setUp(self):
        self.config = FakeConfig()
        self.reload_session = Mock()
        self.updater = WechatSessionUpdater(self.config, self.reload_session)

    def test_rejects_an_unpaired_extension_before_saving_any_session_data(self):
        result = self.updater.update(
            {"cookie": "sid=secret", "token": "123"},
            pairing_code="wrong-code",
        )

        self.assertEqual(result, {"ok": False, "reason": "unauthorized"})
        self.assertNotIn("wechat_mp_cookie", self.config.values)
        self.reload_session.assert_not_called()

    def test_saves_a_paired_browser_session_clears_cooldown_and_reloads_monitor(self):
        result = self.updater.update(
            {"cookie": "sid=secret; data_ticket=value", "token": "123"},
            pairing_code="pairing-code",
        )

        self.assertEqual(result, {"ok": True})
        self.assertEqual(self.config.values["wechat_mp_cookie"], "sid=secret; data_ticket=value")
        self.assertEqual(self.config.values["wechat_mp_token"], "123")
        self.assertEqual(self.config.values["wechat_rate_limited_until"], "0")
        self.reload_session.assert_called_once_with()

    def test_rejects_malformed_session_without_overwriting_the_last_valid_one(self):
        self.config.values["wechat_mp_cookie"] = "existing-cookie"
        self.config.values["wechat_mp_token"] = "existing-token"

        result = self.updater.update({"cookie": "", "token": "123"}, pairing_code="pairing-code")

        self.assertEqual(result, {"ok": False, "reason": "invalid_session"})
        self.assertEqual(self.config.values["wechat_mp_cookie"], "existing-cookie")
        self.reload_session.assert_not_called()

    def test_refreshes_running_service_config_before_validating_a_newly_generated_pairing_code(self):
        config = CachedConfig()
        updater = WechatSessionUpdater(config, self.reload_session)
        config.live_values["wechat_extension_pairing_code"] = "new-code"

        result = updater.update({"cookie": "sid=secret", "token": "123"}, pairing_code="new-code")

        self.assertEqual(result, {"ok": True})
        self.reload_session.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
