#!/usr/bin/env python3
"""
THS Monitor V2 - Main Entry Point
同花顺帖子监控系统 V2 主入口
"""

import sys
import time
import signal
import argparse
import json
from datetime import datetime
from pathlib import Path
from typing import Optional

from database import DatabaseManager
from config_manager import ConfigManager
from cookie_manager import CookieManager
from extension_bridge import ExtensionBridgeServer, ExtensionCollector
from monitor import Monitor
from notification import NotificationSender


BASE_DIR = Path(__file__).resolve().parent


class THSMonitorV2:
    """THS Monitor V2 主类"""

    def __init__(self):
        """初始化监控系统"""
        self.db = DatabaseManager()
        self.config = ConfigManager(self.db)
        self.cookie_manager = CookieManager(self.config)
        self.monitor = Monitor(self.db, self.config)
        self.running = False

        # 告警聚合计数器：连续失败次数达到阈值才推送
        self.ALERT_THRESHOLD = 3  # 连续失败几次才告警
        self._cookie_fail_count = 0   # 当前连续 Cookie 失败次数
        self._cookie_alerted = False  # 本轮失败是否已经告过警

        # 同花顺接口风控告警/刷新防抖
        self._rate_limit_fail_count = 0
        self._rate_limit_alerted = False
        self._rate_limit_cookie_refresh_attempted = False

        # 异常告警防抖：连续异常达到阈值才推送
        self._exception_fail_count = 0
        self._exception_alerted = False

        # Setup signal handlers for graceful shutdown
        signal.signal(signal.SIGINT, self._signal_handler)
        signal.signal(signal.SIGTERM, self._signal_handler)

    def _signal_handler(self, signum, frame):
        """处理终止信号"""
        print("\n\n⚠️  收到终止信号，正在退出...", flush=True)
        self.running = False

    def _runtime_path(self, path: str) -> Path:
        runtime_path = Path(path)
        if not runtime_path.is_absolute():
            runtime_path = BASE_DIR / runtime_path
        return runtime_path

    def _log(self, message: str) -> None:
        """记录日志信息

        Args:
            message: 日志消息
        """
        timestamp = datetime.now().strftime('[%Y-%m-%d %H:%M:%S]')
        log_message = f"{timestamp} {message}"
        if sys.stdout.isatty():
            print(log_message, flush=True)

        try:
            log_file = self._runtime_path(self.config.get_log_path())
            log_file.parent.mkdir(parents=True, exist_ok=True)
            with open(log_file, 'a', encoding='utf-8') as f:
                f.write(log_message + '\n')
        except Exception:
            pass

    def handle_cookie_expiry(self) -> bool:
        """处理 Cookie 过期，自动更新

        Returns:
            更新成功返回 True，否则返回 False
        """
        self._log("🔄 检测到 Cookie 过期，尝试自动更新...")

        # 尝试从浏览器获取新 Cookie
        if self.cookie_manager.fetch_and_update_cookies():
            self._log("✅ Cookie 自动更新成功")

            # 刷新配置
            self.config.refresh()

            # 重建 Monitor 实例以使用新 Cookie
            self.monitor = Monitor(self.db, self.config)

            return True
        else:
            self._log("❌ Cookie 自动更新失败")
            return False

    def handle_rate_limit(self) -> None:
        """处理同花顺接口风控，给本地告警并尝试刷新一次 Cookie。"""
        self._rate_limit_fail_count += 1
        self._log(f"⚠️  同花顺接口持续风控，连续次数: {self._rate_limit_fail_count}")

        if not self._rate_limit_alerted:
            self.send_alert("⚠️ 同花顺接口被风控，监控暂时拿不到新帖。程序会冷却后重试，并尝试刷新 Cookie。")
            self._rate_limit_alerted = True

        if self._rate_limit_cookie_refresh_attempted:
            return

        self._rate_limit_cookie_refresh_attempted = True
        self._log("🔄 风控后尝试刷新 Cookie...")
        if self.cookie_manager.fetch_and_update_cookies():
            self._log("✅ Cookie 刷新成功，后续轮次将使用新 Cookie")
            self.config.refresh()
            self.monitor = Monitor(self.db, self.config)
        else:
            self._log("❌ Cookie 刷新失败，保持风控冷却")

    def send_alert(self, message: str) -> bool:
        """发送告警通知

        Args:
            message: 告警消息

        Returns:
            发送成功返回 True，否则返回 False
        """
        self._log(f"🚨 发送告警: {message}")

        # 创建一个简单的通知对象
        alert_post = {
            "info": {
                "id": f"alert_{int(datetime.now().timestamp())}",
                "ctime": int(datetime.now().timestamp() * 1000),
                "jump_url": ""
            },
            "abstract": {
                "content": message
            }
        }

        notifier = NotificationSender(self.config, self.db)
        return notifier.send(alert_post, "系统告警", is_test=True)

    def _collector_mode(self) -> str:
        return str(self.config.get("collector_mode", "python")).strip().lower()

    def _extension_bridge_port(self) -> int:
        value = self.config.get("extension_bridge_port", "18765")
        try:
            return int(value)
        except (TypeError, ValueError):
            return 18765

    def run_extension_collector_mode(self) -> None:
        """运行 Chrome 插件采集模式。"""
        port = self._extension_bridge_port()
        self._log("🚀 启动 Chrome 插件采集模式...")
        self._log(f"📡 本地桥接地址: http://127.0.0.1:{port}")

        collector = ExtensionCollector(self.db, self.monitor, log=self._log)
        bridge = ExtensionBridgeServer(collector, port=port)
        bridge.start()

        self.running = True
        try:
            while self.running:
                time.sleep(5)
                self.config.refresh()
                if self._collector_mode() != "extension":
                    self._log("🔁 采集模式已切回本地请求，停止插件桥接服务")
                    break
        finally:
            bridge.stop()
            self._log("👋 Chrome 插件采集桥接已停止")

    def run_continuous_monitor(self) -> None:
        """运行持续监控模式"""
        if self._collector_mode() == "extension":
            self.run_extension_collector_mode()
            return

        self._log("🚀 启动持续监控模式...")
        self._log(f"⏰ 检查间隔: {self.config.get_check_interval()} 秒")

        self.running = True
        check_interval = self.config.get_check_interval()

        while self.running:
            try:
                # 执行检查
                stats = self.monitor.check_all_users()

                # 处理 Cookie 过期
                if stats.get('cookie_expired'):
                    if self.handle_cookie_expiry():
                        # Cookie 更新成功，重新检查
                        self._log("🔄 使用新 Cookie 重新检查...")
                        stats = self.monitor.check_all_users()

                    # 如果更新后仍然过期，进入聚合计数
                    if stats.get('cookie_expired'):
                        self._cookie_fail_count += 1
                        self._log(f"⚠️  Cookie 持续过期，连续失败次数: {self._cookie_fail_count}/{self.ALERT_THRESHOLD}")
                        if self._cookie_fail_count >= self.ALERT_THRESHOLD and not self._cookie_alerted:
                            self.send_alert(f"⚠️ Cookie 已过期且自动更新失败，连续失败 {self._cookie_fail_count} 次，请手动更新！")
                            self._cookie_alerted = True
                    else:
                        # Cookie 恢复正常，重置计数
                        if self._cookie_fail_count > 0:
                            self._log(f"✅ Cookie 已恢复，重置失败计数（之前连续失败 {self._cookie_fail_count} 次）")
                        self._cookie_fail_count = 0
                        self._cookie_alerted = False
                else:
                    # 本轮无 Cookie 过期，重置计数
                    if self._cookie_fail_count > 0:
                        self._log(f"✅ Cookie 已恢复，重置失败计数（之前连续失败 {self._cookie_fail_count} 次）")
                    self._cookie_fail_count = 0
                    self._cookie_alerted = False

                if stats.get('rate_limited'):
                    self.handle_rate_limit()
                else:
                    if self._rate_limit_fail_count > 0:
                        self._log(f"✅ 同花顺接口风控已恢复，重置计数（之前连续 {self._rate_limit_fail_count} 次）")
                    self._rate_limit_fail_count = 0
                    self._rate_limit_alerted = False
                    self._rate_limit_cookie_refresh_attempted = False

                # 异常恢复时重置异常计数
                self._exception_fail_count = 0
                self._exception_alerted = False

                # 热更新检查间隔
                check_interval = self.config.get_check_interval()
                sleep_interval = check_interval
                if stats.get('rate_limited'):
                    sleep_interval = self.config.get_rate_limit_backoff_seconds()
                    self._log(f"🧊 同花顺接口风控冷却 {sleep_interval} 秒后再检查")

                # 等待下一次检查
                if self.running:
                    self._log(f"💤 等待 {sleep_interval} 秒后进行下一次检查...")
                    time.sleep(sleep_interval)

            except KeyboardInterrupt:
                break
            except Exception as e:
                self._log(f"❌ 监控异常: {e}")
                self._exception_fail_count += 1
                if self._exception_fail_count >= self.ALERT_THRESHOLD and not self._exception_alerted:
                    self.send_alert(f"❌ 监控持续异常，连续发生 {self._exception_fail_count} 次: {e}")
                    self._exception_alerted = True
                # 等待后继续
                if self.running:
                    time.sleep(check_interval)

        self._log("👋 监控已停止")

    def run_test(self) -> None:
        """运行测试模式 - 发送所有用户的最新帖子"""
        self._log("🧪 启动测试模式...")

        users = self.db.get_all_users(enabled_only=True)

        if not users:
            self._log("⚠️  没有启用的用户")
            return

        self._log(f"📋 找到 {len(users)} 个启用的用户")

        notifier = NotificationSender(self.config, self.db)
        success_count = 0
        failed_count = 0

        for user in users:
            user_code = user['user_code']
            user_name = user.get('user_name') or user_code

            self._log(f"🔍 测试用户: {user_name} ({user_code})")

            # 获取最新帖子
            latest_post = self.monitor.get_latest_post(user_code)

            if not latest_post:
                self._log(f"⚠️  用户 {user_name} 没有帖子或获取失败")
                failed_count += 1
                if self.monitor.cookie_expired:
                    self._log("⚠️  Cookie 已过期，停止测试剩余用户")
                    break
                if self.monitor.rate_limited:
                    self._log("⚠️  接口被限流/风控，停止测试剩余用户")
                    break
                continue

            # 发送测试通知
            if notifier.send(latest_post, user_name, is_test=True):
                success_count += 1
                self._log(f"✅ {user_name} 测试推送成功")
            else:
                failed_count += 1
                self._log(f"❌ {user_name} 测试推送失败")

        self._log("=" * 60)
        self._log(f"📊 测试完成: 成功 {success_count}/{len(users)}, 失败 {failed_count}")

    def run_saved_post_test(self) -> None:
        """使用数据库中最近一条已保存帖子发送测试通知"""
        self._log("🧪 启动本地已保存帖子测试模式...")

        rows = self.db.execute_query(
            """
            SELECT post_data, user_name
            FROM posts
            WHERE post_data IS NOT NULL AND post_data != ''
            ORDER BY sent_at DESC
            LIMIT 1
            """
        )

        if not rows:
            self._log("⚠️  数据库中没有已保存的帖子")
            return

        row = rows[0]
        try:
            post = json.loads(row["post_data"])
        except (TypeError, json.JSONDecodeError) as e:
            self._log(f"❌ 已保存帖子解析失败: {e}")
            return

        user_name = row.get("user_name") or "本地测试"
        notifier = NotificationSender(self.config, self.db)

        if notifier.send(post, user_name, is_test=True):
            self._log(f"✅ 已保存帖子测试通知成功: {user_name}")
        else:
            self._log(f"❌ 已保存帖子测试通知失败: {user_name}")

    def run_saved_posts_test(self) -> None:
        """每个博主使用数据库中最近一条已保存帖子发送测试通知"""
        self._log("🧪 启动本地已保存帖子批量测试模式...")

        rows = self.db.execute_query(
            """
            SELECT p.post_data, p.user_name
            FROM posts p
            JOIN (
                SELECT user_code, MAX(sent_at) AS latest_sent_at
                FROM posts
                WHERE post_data IS NOT NULL AND post_data != ''
                GROUP BY user_code
            ) latest
                ON p.user_code = latest.user_code
                AND p.sent_at = latest.latest_sent_at
            ORDER BY p.sent_at DESC
            """
        )

        if not rows:
            self._log("⚠️  数据库中没有已保存的帖子")
            return

        notifier = NotificationSender(self.config, self.db)
        success_count = 0
        failed_count = 0

        for row in rows:
            user_name = row.get("user_name") or "本地测试"
            try:
                post = json.loads(row["post_data"])
            except (TypeError, json.JSONDecodeError) as e:
                self._log(f"❌ 已保存帖子解析失败: {user_name}: {e}")
                failed_count += 1
                continue

            if notifier.send(post, user_name, is_test=True):
                self._log(f"✅ 已保存帖子测试通知成功: {user_name}")
                success_count += 1
            else:
                self._log(f"❌ 已保存帖子测试通知失败: {user_name}")
                failed_count += 1

        self._log("=" * 60)
        self._log(f"📊 已保存帖子批量测试完成: 成功 {success_count}/{len(rows)}, 失败 {failed_count}")

    def run_single_check(self) -> None:
        """运行单次检查模式"""
        self._log("🔍 启动单次检查模式...")

        stats = self.monitor.check_all_users()

        # 处理 Cookie 过期
        if stats.get('cookie_expired'):
            self._log("⚠️  检测到 Cookie 过期")
            if self.handle_cookie_expiry():
                self._log("🔄 使用新 Cookie 重新检查...")
                stats = self.monitor.check_all_users()

        self._log(f"✅ 检查完成: 成功 {stats['success']}/{stats['total']}, 失败 {stats['failed']}")

    def init_config(self) -> None:
        """初始化配置 - 设置默认配置并添加默认用户"""
        self._log("🔧 初始化配置...")

        # 设置默认配置
        default_configs = {
            "pushplus_token": "",
            "pushplus_url": "https://www.pushplus.plus/send",
            "pushplus_channel": "clawbot",
            "bark_server_url": "https://api.day.app",
            "bark_device_key": "",
            "bark_group": "OpenWatch",
            "bark_ttl": "600",
            "notification_channels": "macos",
            "macos_alert_mode": "notification",
            "macos_sound": "Glass",
            "check_interval": "20",
            "rate_limit_backoff_seconds": "1800",
            "request_pause_seconds": "2",
            "notification_retention_days": "7",
            "collector_mode": "python",
            "extension_bridge_port": "18765",
            "log_path": "logs/ths-monitor.log"
        }

        for key, value in default_configs.items():
            if not self.config.get(key):
                self.config.set(key, value)
                self._log(f"✅ 设置默认配置: {key} = {value}")

        # 添加默认用户（来自计划）
        default_users = [
            ("yyktkkw6cx88m6b2056ca", "基哥yyc"),
            ("10wvplot8nro4ffe6c86bc", "逗比的土豆"),
            ("yyktkkwfnw88m6b20314", " conservatism 保守"),
            ("yyktkkw49b88m6b20316", "陈思阳ko"),
            ("yyktkkwfxc88m6b2057c", "荣儿荣")
        ]

        for user_code, user_name in default_users:
            if self.db.add_user(user_code, user_name, enabled=1):
                self._log(f"✅ 添加用户: {user_name} ({user_code})")

        self._log("✅ 配置初始化完成")
        self._log("⚠️  请设置 PushPlus Token:")
        self._log(f"   python3 {__file__} --set-config pushplus_token YOUR_TOKEN")

    def cmd_list_users(self) -> None:
        """列出所有用户及其状态"""
        self._log("📋 用户列表:")
        self._log("=" * 60)

        users = self.db.get_all_users()

        if not users:
            self._log("⚠️  没有用户")
            return

        for user in users:
            user_code = user['user_code']
            user_name = user.get('user_name') or '未设置'
            enabled = user.get('enabled', 0)
            status = "✅ 启用" if enabled else "❌ 禁用"
            frequency = "高频" if user.get('monitor_frequency') == "high" else "低频"
            self._log(f"{status} | {frequency} | {user_name} ({user_code})")

        self._log("=" * 60)
        enabled_count = sum(1 for u in users if u.get('enabled', 0))
        self._log(f"总计: {len(users)} 个用户, {enabled_count} 个启用")

    def cmd_add_user(self, user_code: str, user_name: str) -> None:
        """添加用户

        Args:
            user_code: 用户代码
            user_name: 用户名称
        """
        self._log(f"➕ 添加用户: {user_name} ({user_code})")

        if self.db.add_user(user_code, user_name, enabled=1):
            self._log(f"✅ 用户添加成功: {user_name}")
        else:
            self._log(f"❌ 用户添加失败: {user_name} (可能已存在)")

    def cmd_remove_user(self, user_code: str) -> None:
        """禁用用户

        Args:
            user_code: 用户代码
        """
        self._log(f"🚫 禁用用户: {user_code}")

        if self.db.set_user_enabled(user_code, 0):
            self._log(f"✅ 用户已禁用: {user_code}")
        else:
            self._log(f"❌ 禁用用户失败: {user_code} (可能不存在)")

    def cmd_enable_user(self, user_code: str) -> None:
        """启用用户

        Args:
            user_code: 用户代码
        """
        self._log(f"✅ 启用用户: {user_code}")

        if self.db.set_user_enabled(user_code, 1):
            self._log(f"✅ 用户已启用: {user_code}")
        else:
            self._log(f"❌ 启用用户失败: {user_code} (可能不存在)")

    def cmd_set_frequency(self, user_code: str, monitor_frequency: str) -> None:
        """设置用户监控频率"""
        self._log(f"⏱️  设置用户监控频率: {user_code} -> {monitor_frequency}")

        if self.db.set_user_frequency(user_code, monitor_frequency):
            self._log(f"✅ 用户监控频率已更新: {user_code} -> {monitor_frequency}")
        else:
            self._log(f"❌ 更新用户监控频率失败: {user_code}")

    def cmd_update_cookie(self) -> None:
        """手动更新 Cookie"""
        self._log("🔄 手动更新 Cookie...")

        if self.cookie_manager.fetch_and_update_cookies():
            self._log("✅ Cookie 更新成功")

            # 刷新配置
            self.config.refresh()

            # 重建 Monitor 实例以使用新 Cookie
            self.monitor = Monitor(self.db, self.config)
        else:
            self._log("❌ Cookie 更新失败")

    def cmd_show_config(self) -> None:
        """显示当前配置"""
        self._log("📝 当前配置:")
        self._log("=" * 60)

        # 获取所有配置项
        config_items = [
            ("pushplus_token", "PushPlus Token"),
            ("pushplus_url", "PushPlus URL"),
            ("pushplus_channel", "PushPlus Channel"),
            ("bark_server_url", "Bark 服务地址"),
            ("bark_device_key", "Bark 设备密钥"),
            ("bark_group", "Bark 分组"),
            ("bark_ttl", "Bark TTL (秒)"),
            ("notification_channels", "通知通道"),
            ("macos_alert_mode", "macOS提醒模式"),
            ("macos_sound", "macOS通知声音"),
            ("check_interval", "检查间隔 (秒)"),
            ("rate_limit_backoff_seconds", "接口风控冷却 (秒)"),
            ("request_pause_seconds", "用户请求间隔 (秒)"),
            ("notification_retention_days", "本地通知详情保留天数"),
            ("collector_mode", "采集模式"),
            ("extension_bridge_port", "Chrome 插件桥接端口"),
            ("log_path", "日志路径")
        ]

        for key, display_name in config_items:
            value = self.config.get(key)
            if key in {"pushplus_token", "bark_device_key"} and value:
                # 隐藏 Token 的大部分内容
                if len(value) > 8:
                    value = value[:4] + "****" + value[-4:]
                else:
                    value = "****"
            self._log(f"{display_name}: {value or '(未设置)'}")

        self._log("=" * 60)


def main():
    """主函数 - 命令行入口"""
    parser = argparse.ArgumentParser(
        description="THS Monitor V2 - 同花顺帖子监控系统",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
命令说明:
  init         初始化配置（设置默认配置和用户）
  test         测试模式（发送所有用户的最新帖子）
  test-saved   使用数据库最近一条已保存真实帖子测试通知
  test-saved-all 每个博主各发一条最近已保存真实帖子
  monitor      持续监控模式（循环检查）
  list         列出所有用户及其状态
  add          添加用户 (需要 --user-code 和 --user-name)
  remove       禁用用户 (需要 --user-code)
  enable       启用用户 (需要 --user-code)
  set-frequency 设置用户监控频率 high/low (需要 --user-code 和 --frequency)
  update-cookie 手动更新 Cookie
  config       显示当前配置
  (无参数)      单次检查模式（默认）

示例:
  python3 ths_monitor_v2.py init
  python3 ths_monitor_v2.py test
  python3 ths_monitor_v2.py monitor
  python3 ths_monitor_v2.py test-saved
  python3 ths_monitor_v2.py test-saved-all
  python3 ths_monitor_v2.py list
  python3 ths_monitor_v2.py add --user-code CODE --user-name NAME
  python3 ths_monitor_v2.py remove --user-code CODE
  python3 ths_monitor_v2.py enable --user-code CODE
  python3 ths_monitor_v2.py set-frequency --user-code CODE --frequency high
  python3 ths_monitor_v2.py update-cookie
  python3 ths_monitor_v2.py config
  python3 ths_monitor_v2.py
        """
    )

    parser.add_argument(
        'command',
        nargs='?',
        choices=['init', 'test', 'test-saved', 'test-saved-all', 'monitor', 'list', 'add', 'remove', 'enable', 'set-frequency', 'update-cookie', 'config'],
        help='命令: init, test, test-saved, test-saved-all, monitor, list, add, remove, enable, set-frequency, update-cookie, config (默认: 单次检查)',
        default=None
    )

    parser.add_argument(
        '--set-config',
        metavar='KEY VALUE',
        nargs=2,
        help='设置配置项 (例如: --set-config pushplus_token YOUR_TOKEN)'
    )

    parser.add_argument(
        '--user-code',
        metavar='CODE',
        help='用户代码 (用于 add/remove/enable 命令)'
    )

    parser.add_argument(
        '--user-name',
        metavar='NAME',
        help='用户名称 (用于 add 命令)'
    )

    parser.add_argument(
        '--frequency',
        choices=['high', 'low'],
        help='用户监控频率: high=30秒, low=1分钟'
    )

    args = parser.parse_args()

    # 处理配置设置
    if args.set_config:
        key, value = args.set_config
        db = DatabaseManager()
        config = ConfigManager(db)
        if config.set(key, value):
            print(f"✅ 配置已设置: {key} = {value}")
        else:
            print(f"❌ 配置设置失败: {key}")
        return

    # 创建监控实例
    monitor_v2 = THSMonitorV2()

    # 执行命令
    if args.command == 'init':
        monitor_v2.init_config()
    elif args.command == 'test':
        monitor_v2.run_test()
    elif args.command == 'test-saved':
        monitor_v2.run_saved_post_test()
    elif args.command == 'test-saved-all':
        monitor_v2.run_saved_posts_test()
    elif args.command == 'monitor':
        monitor_v2.run_continuous_monitor()
    elif args.command == 'list':
        monitor_v2.cmd_list_users()
    elif args.command == 'add':
        if not args.user_code or not args.user_name:
            print("❌ 错误: add 命令需要 --user-code 和 --user-name 参数")
            return
        monitor_v2.cmd_add_user(args.user_code, args.user_name)
    elif args.command == 'remove':
        if not args.user_code:
            print("❌ 错误: remove 命令需要 --user-code 参数")
            return
        monitor_v2.cmd_remove_user(args.user_code)
    elif args.command == 'enable':
        if not args.user_code:
            print("❌ 错误: enable 命令需要 --user-code 参数")
            return
        monitor_v2.cmd_enable_user(args.user_code)
    elif args.command == 'set-frequency':
        if not args.user_code or not args.frequency:
            print("❌ 错误: set-frequency 命令需要 --user-code 和 --frequency 参数")
            return
        monitor_v2.cmd_set_frequency(args.user_code, args.frequency)
    elif args.command == 'update-cookie':
        monitor_v2.cmd_update_cookie()
    elif args.command == 'config':
        monitor_v2.cmd_show_config()
    else:
        # 默认: 单次检查
        monitor_v2.run_single_check()


if __name__ == "__main__":
    main()
