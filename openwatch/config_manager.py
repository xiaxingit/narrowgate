#!/usr/bin/env python3
"""配置管理器 - 从数据库读取配置并缓存，支持热更新"""

import json
import threading
from typing import Dict, Any
from database import DatabaseManager

class ConfigManager:
    """配置管理器 - 单例模式，提供配置缓存和热更新"""

    _instance = None
    _lock = threading.Lock()

    def __new__(cls, db_manager: DatabaseManager = None):
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = super().__new__(cls)
                    cls._instance._initialized = False
        return cls._instance

    def __init__(self, db_manager: DatabaseManager = None):
        if self._initialized:
            return

        self.db = db_manager or DatabaseManager()
        self._cache: Dict[str, Any] = {}
        self._cache_lock = threading.RLock()

        # 加载配置
        self._load_configs()
        self._initialized = True

    def _load_configs(self):
        """从数据库加载所有配置到缓存"""
        with self._cache_lock:
            self._cache = self.db.get_all_configs()

    def get(self, key: str, default: Any = "") -> Any:
        """获取配置值"""
        with self._cache_lock:
            return self._cache.get(key, default)

    def set(self, key: str, value: Any) -> bool:
        """设置配置值并更新到数据库"""
        try:
            value_str = json.dumps(value) if not isinstance(value, str) else value
        except (TypeError, ValueError) as e:
            print(f"❌ 配置值序列化失败: {e}")
            return False

        if self.db.set_config(key, value_str):
            with self._cache_lock:
                self._cache[key] = value
            return True
        return False

    def refresh(self):
        """从数据库重新加载配置（热更新）"""
        try:
            new_configs = self.db.get_all_configs()
            with self._cache_lock:
                self._cache = new_configs
        except Exception as e:
            print(f"❌ 刷新配置失败: {e}")
            # 不更新缓存，保持原有配置

    # ==================== 便捷方法 - THS 相关配置 ====================

    def get_pushplus_token(self) -> str:
        """获取 PushPlus Token"""
        return self.get("pushplus_token", "")

    def get_pushplus_url(self) -> str:
        """获取 PushPlus URL"""
        return self.get("pushplus_url", "https://www.pushplus.plus/send")

    def get_pushplus_channel(self) -> str:
        """获取 PushPlus 频道"""
        return self.get("pushplus_channel", "clawbot")

    def get_bark_server_url(self) -> str:
        """获取 Bark 服务地址，兼容自托管服务。"""
        return self.get("bark_server_url", "https://api.day.app").rstrip("/")

    def get_bark_device_key(self) -> str:
        """获取 Bark 设备密钥。"""
        return self.get("bark_device_key", "")

    def get_bark_group(self) -> str:
        """获取 Bark 通知分组。"""
        return self.get("bark_group", "OpenWatch")

    def get_bark_ttl(self) -> int:
        """获取 Bark 推送在服务端的保留秒数。"""
        try:
            return max(0, int(self.get("bark_ttl", "600")))
        except (TypeError, ValueError):
            return 600

    def get_mangeyun_api_key(self) -> str:
        """获取仅供曼格云 API 使用的本地密钥。"""
        return self.get("mangeyun_api_key", "")

    def set_mangeyun_api_key(self, api_key: str) -> bool:
        """保存曼格云 API Key；调用方不得记录其内容。"""
        return bool(api_key and self.set("mangeyun_api_key", api_key))

    def get_notification_channels(self) -> str:
        """获取启用的通知通道，逗号分隔"""
        return self.get("notification_channels", "macos")

    def get_wechat_mp_cookie(self) -> str:
        """获取微信公众号后台会话 Cookie。"""
        return self.get("wechat_mp_cookie", "")

    def get_wechat_mp_token(self) -> str:
        """获取微信公众号后台会话 Token。"""
        return self.get("wechat_mp_token", "")

    def set_wechat_mp_session(self, cookie: str, token: str) -> bool:
        """保存已验证的会话；调用方不得记录密钥内容。"""
        return bool(
            cookie and token
            and self.set("wechat_mp_cookie", cookie)
            and self.set("wechat_mp_token", token)
        )

    def get_macos_alert_mode(self) -> str:
        """获取 macOS 通知模式: notification 或 dialog"""
        return self.get("macos_alert_mode", "notification")

    def get_macos_sound(self) -> str:
        """获取 macOS 通知声音"""
        return self.get("macos_sound", "Glass")

    def get_ths_cookies(self) -> Dict[str, str]:
        """获取同花顺 Cookie"""
        cookie_str = self.get("ths_cookies", "{}")
        try:
            return json.loads(cookie_str)
        except (json.JSONDecodeError, ValueError):
            return {}

    def set_ths_cookies(self, cookies: Dict[str, str]) -> bool:
        """设置同花顺 Cookie"""
        return self.set("ths_cookies", json.dumps(cookies))

    def get_ths_headers(self) -> Dict[str, str]:
        """获取同花顺请求头"""
        header_str = self.get("ths_headers", "{}")
        try:
            return json.loads(header_str)
        except (json.JSONDecodeError, ValueError):
            return {}

    def set_ths_headers(self, headers: Dict[str, str]) -> bool:
        """设置同花顺请求头"""
        return self.set("ths_headers", json.dumps(headers))

    def get_check_interval(self) -> int:
        """获取检测间隔（秒）"""
        value = self.get("check_interval", 20)
        try:
            return int(value)
        except (ValueError, TypeError):
            return 20

    def get_rate_limit_backoff_seconds(self) -> int:
        """获取同花顺接口风控后的冷却时间（秒）"""
        value = self.get("rate_limit_backoff_seconds", 1800)
        try:
            return int(value)
        except (ValueError, TypeError):
            return 1800

    def get_request_pause_seconds(self) -> int:
        """获取同一轮检查中用户请求之间的暂停时间（秒）"""
        value = self.get("request_pause_seconds", 2)
        try:
            return max(0, int(value))
        except (ValueError, TypeError):
            return 2

    def get_notification_retention_days(self) -> int:
        """获取本地通知详情文件保留天数"""
        value = self.get("notification_retention_days", 7)
        try:
            return int(value)
        except (ValueError, TypeError):
            return 7

    def get_log_path(self) -> str:
        """获取日志文件路径"""
        return self.get("log_path", "logs/ths-monitor.log")


def test_config_manager():
    from database import DatabaseManager

    db = DatabaseManager()
    config = ConfigManager(db)

    # 测试设置和获取
    config.set("test_key", "test_value")
    assert config.get("test_key") == "test_value"
    print("✅ 配置读写成功")

    # 测试 Cookie 存储
    test_cookies = {"v": "test123", "u_ukey": "abc"}
    config.set_ths_cookies(test_cookies)
    assert config.get_ths_cookies()["v"] == "test123"
    print("✅ Cookie 存储成功")

    # 测试刷新
    config.set("refresh_test", "before")
    config.db.set_config("refresh_test", "after")
    config.refresh()
    assert config.get("refresh_test") == "after"
    print("✅ 热更新成功")

    # 清理
    config.db.delete_config("test_key")
    config.db.delete_config("refresh_test")

if __name__ == "__main__":
    test_config_manager()
