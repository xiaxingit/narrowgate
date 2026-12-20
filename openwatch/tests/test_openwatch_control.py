import unittest
from pathlib import Path
from types import SimpleNamespace

from openwatch_control import OpenWatchController


class RecordingRunner:
    def __init__(self, loaded_labels=()):
        self.loaded_labels = set(loaded_labels)
        self.calls = []

    def __call__(self, command, **_kwargs):
        self.calls.append(command)
        if command[1] == "print":
            label = command[-1].rsplit("/", 1)[-1]
            return SimpleNamespace(returncode=0 if label in self.loaded_labels else 113, stdout="")
        return SimpleNamespace(returncode=0, stdout="")


class FakeConfig:
    def __init__(self, channels="bark"):
        self.channels = channels

    def get_notification_channels(self):
        return self.channels

    def set(self, key, value):
        if key != "notification_channels":
            return False
        self.channels = value
        return True


class OpenWatchControllerTest(unittest.TestCase):
    def setUp(self):
        self.root = Path("/tmp/openwatch-launch-agents")

    def test_enabling_unloaded_source_registers_and_starts_it(self):
        runner = RecordingRunner()
        controller = OpenWatchController(runner=runner, uid=501, launch_agents_dir=self.root)

        controller.enable_source("mangeyun-wechat")

        domain = "gui/501"
        label = "com.user.openwatch-mangeyun-wechat"
        self.assertIn(["launchctl", "enable", f"{domain}/{label}"], runner.calls)
        self.assertIn(
            ["launchctl", "bootstrap", domain, str(self.root / f"{label}.plist")],
            runner.calls,
        )
        self.assertIn(["launchctl", "kickstart", "-k", f"{domain}/{label}"], runner.calls)

    def test_switching_notification_channels_restarts_only_loaded_sources(self):
        runner = RecordingRunner({"com.user.openwatch-mangeyun-wechat"})
        controller = OpenWatchController(runner=runner, uid=501, launch_agents_dir=self.root)
        config = FakeConfig()

        controller.set_notification_channels(config, "bark,macos")

        self.assertEqual(config.channels, "bark,macos")
        self.assertIn(
            ["launchctl", "kickstart", "-k", "gui/501/com.user.openwatch-mangeyun-wechat"],
            runner.calls,
        )
        self.assertNotIn(
            ["launchctl", "kickstart", "-k", "gui/501/com.user.openwatch-mifengs"],
            runner.calls,
        )

    def test_invalid_notification_channel_is_rejected_without_writing_config(self):
        controller = OpenWatchController(runner=RecordingRunner(), uid=501, launch_agents_dir=self.root)
        config = FakeConfig()

        with self.assertRaises(ValueError):
            controller.set_notification_channels(config, "bark,email")

        self.assertEqual(config.channels, "bark")

    def test_douyin_source_maps_to_its_launchd_label(self):
        from openwatch_control import SOURCE_LABELS

        self.assertEqual(SOURCE_LABELS["douyin"], "com.user.openwatch-douyin")


if __name__ == "__main__":
    unittest.main()
