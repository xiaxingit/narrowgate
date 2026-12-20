#!/usr/bin/env python3
"""OpenWatch 来源与通知渠道的本机控制入口。"""

import argparse
import os
import subprocess
from pathlib import Path
from typing import Callable, Dict, List, Optional

from config_manager import ConfigManager
from database import DatabaseManager


SUPPORTED_NOTIFICATION_CHANNELS = {"bark", "macos", "pushplus"}
SOURCE_LABELS = {
    "ths": "com.user.ths-monitor",
    "mifengs": "com.user.openwatch-mifengs",
    "wechat-direct": "com.user.openwatch-wechat",
    "mangeyun-wechat": "com.user.openwatch-mangeyun-wechat",
    "xhs": "com.user.openwatch-xhs",
    "weibo": "com.user.openwatch-weibo",
    "douyin": "com.user.openwatch-douyin",
    "taoguba": "com.user.openwatch-taoguba",
}


class OpenWatchController:
    def __init__(
        self,
        runner: Callable = subprocess.run,
        uid: Optional[int] = None,
        launch_agents_dir: Optional[Path] = None,
    ):
        self.runner = runner
        self.uid = os.getuid() if uid is None else uid
        self.launch_agents_dir = launch_agents_dir or (Path.home() / "Library" / "LaunchAgents")

    @property
    def domain(self) -> str:
        return f"gui/{self.uid}"

    def _label(self, source: str) -> str:
        try:
            return SOURCE_LABELS[source]
        except KeyError as error:
            raise ValueError(f"未知监控来源: {source}") from error

    def _run(self, command: List[str]):
        return self.runner(command, capture_output=True, text=True, check=False)

    def is_loaded(self, source: str) -> bool:
        label = self._label(source)
        result = self._run(["launchctl", "print", f"{self.domain}/{label}"])
        return result.returncode == 0

    def is_running(self, source: str) -> bool:
        label = self._label(source)
        result = self._run(["launchctl", "print", f"{self.domain}/{label}"])
        return result.returncode == 0 and "state = running" in (result.stdout or "")

    def enable_source(self, source: str) -> None:
        label = self._label(source)
        service = f"{self.domain}/{label}"
        self._run(["launchctl", "enable", service])
        if not self.is_loaded(source):
            self._run(["launchctl", "bootstrap", self.domain, str(self.launch_agents_dir / f"{label}.plist")])
        self._run(["launchctl", "kickstart", "-k", service])

    def disable_source(self, source: str) -> None:
        label = self._label(source)
        service = f"{self.domain}/{label}"
        self._run(["launchctl", "disable", service])
        if self.is_loaded(source):
            self._run(["launchctl", "bootout", service])

    def set_notification_channels(self, config: ConfigManager, value: str) -> str:
        channels = [channel.strip().lower() for channel in value.split(",") if channel.strip()]
        if not channels or any(channel not in SUPPORTED_NOTIFICATION_CHANNELS for channel in channels):
            supported = ", ".join(sorted(SUPPORTED_NOTIFICATION_CHANNELS))
            raise ValueError(f"通知渠道只能是: {supported}")
        normalized = ",".join(dict.fromkeys(channels))
        if not config.set("notification_channels", normalized):
            raise RuntimeError("保存通知渠道失败")
        for source in SOURCE_LABELS:
            if self.is_loaded(source):
                label = self._label(source)
                self._run(["launchctl", "kickstart", "-k", f"{self.domain}/{label}"])
        return normalized


def _print_status(controller: OpenWatchController, config: ConfigManager) -> None:
    print(f"通知渠道: {config.get_notification_channels() or '未配置'}")
    for source in SOURCE_LABELS:
        state = "运行中" if controller.is_running(source) else ("已加载" if controller.is_loaded(source) else "未加载")
        print(f"{source}: {state}")


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="OpenWatch 来源与通知渠道控制")
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("status", help="查看来源与通知渠道状态")

    source_parser = subparsers.add_parser("source", help="启用或停用一个监控来源")
    source_parser.add_argument("action", choices=["enable", "disable"])
    source_parser.add_argument("source", choices=sorted(SOURCE_LABELS))

    channels_parser = subparsers.add_parser("channels", help="设置通知渠道")
    channels_parser.add_argument("value", nargs="?", help="bark、macos、pushplus，或逗号组合")
    args = parser.parse_args(argv)

    controller = OpenWatchController()
    config = ConfigManager(DatabaseManager())
    if args.command == "status":
        _print_status(controller, config)
        return 0
    if args.command == "source":
        if args.action == "enable":
            controller.enable_source(args.source)
            print(f"已启用并启动: {args.source}")
        else:
            controller.disable_source(args.source)
            print(f"已停用: {args.source}")
        return 0
    if not args.value:
        print(f"通知渠道: {config.get_notification_channels() or '未配置'}")
        return 0
    try:
        channels = controller.set_notification_channels(config, args.value)
    except (RuntimeError, ValueError) as error:
        print(f"❌ {error}")
        return 1
    print(f"通知渠道已切换为: {channels}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
