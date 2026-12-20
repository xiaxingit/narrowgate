#!/usr/bin/env python3
"""通过曼格云公众号订阅事件监控公开文章。"""

import argparse
import getpass
import json
import time
from datetime import datetime, time as clock_time
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

import requests

from config_manager import ConfigManager
from database import DatabaseManager
from notification import NotificationSender


MANGEYUN_MONITOR_URL = "https://api.we-media.cn/openapi/wechat-publication-alerts-api/monitor"
DEFAULT_INTERVAL_SECONDS = 300
MONITOR_TIMEZONE = ZoneInfo("Asia/Shanghai")
WEEKDAY_MONITOR_START = clock_time(9, 27)
WEEKDAY_MONITOR_END = clock_time(9, 30)


class MangeyunAPIError(RuntimeError):
    """曼格云 API 请求或响应失败。"""


class MangeyunWechatClient:
    """曼格云公众号发文提醒 API 的最小只读客户端。"""

    def __init__(self, api_key: str, session: Optional[requests.Session] = None):
        self.api_key = (api_key or "").strip()
        if not self.api_key:
            raise MangeyunAPIError("未配置曼格云 API Key")
        self.session = session or requests.Session()

    def _request(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        try:
            response = self.session.post(
                MANGEYUN_MONITOR_URL,
                headers={"X-API-Key": self.api_key, "Content-Type": "application/json"},
                json=payload,
                timeout=15,
            )
        except requests.RequestException as error:
            raise MangeyunAPIError("请求曼格云 API 失败") from error
        if response.status_code != 200:
            raise MangeyunAPIError(f"曼格云 API 返回 HTTP {response.status_code}")
        try:
            data = response.json()
        except ValueError as error:
            raise MangeyunAPIError("曼格云 API 返回非 JSON 数据") from error
        if not isinstance(data, dict) or data.get("code") != "OK":
            raise MangeyunAPIError("曼格云 API 返回非成功状态")
        result = data.get("data")
        if not isinstance(result, dict):
            raise MangeyunAPIError("曼格云 API 缺少 data")
        return result

    def list_events(self, subscription_id: str) -> List[Dict[str, Any]]:
        subscription_id = (subscription_id or "").strip()
        if not subscription_id:
            raise ValueError("subscription ID 不能为空")
        data = self._request({
            "action": "events",
            "subscriptionId": subscription_id,
            "page": 1,
            "pageSize": 100,
            "unreadOnly": False,
        })
        return [item for item in data.get("items", []) if isinstance(item, dict)]


def _to_milliseconds(timestamp: Any) -> int:
    if not isinstance(timestamp, str) or not timestamp:
        return 0
    try:
        return int(datetime.fromisoformat(timestamp.replace("Z", "+00:00")).timestamp() * 1000)
    except ValueError:
        return 0


def normalize_event(event: Dict[str, Any]) -> Dict[str, Any]:
    """仅使用公开 events 契约字段映射到既有通知结构。"""
    group = event.get("group") if isinstance(event.get("group"), dict) else {}
    event_id = str(event.get("id") or "")
    group_id = str(group.get("id") or event_id)
    title = str(group.get("title") or "未命名文章")
    digest = str(event.get("digest") or title)
    return {
        "info": {
            "id": event_id,
            "ctime": _to_milliseconds(group.get("groupAt") or event.get("createdAt")),
            "jump_url": str(group.get("url") or ""),
            "group_id": group_id,
        },
        "abstract": {"content": digest},
        "title": {"content": title},
        "image": {"urls": []},
    }


class MangeyunWechatMonitor:
    """轮询已购买订阅的 events，并以事件 ID 做可靠投递去重。"""

    def __init__(
        self,
        db_manager: Optional[DatabaseManager] = None,
        notifier: Optional[NotificationSender] = None,
        client: Optional[MangeyunWechatClient] = None,
        config_manager: Optional[ConfigManager] = None,
    ):
        self.db = db_manager or DatabaseManager()
        self.config = config_manager or ConfigManager(self.db)
        self.notifier = notifier or NotificationSender(config_manager=self.config, db_manager=self.db)
        self.client = client or MangeyunWechatClient(self.config.get_mangeyun_api_key())
        self._last_checked_at: Dict[str, float] = {}

    def add_account(self, subscription_id: str, biz: str, account_name: str, interval_seconds: int = DEFAULT_INTERVAL_SECONDS) -> bool:
        return self.db.add_mangeyun_wechat_account(subscription_id, biz, account_name, interval_seconds)

    def check_account(self, subscription_id: str) -> bool:
        account = self.db.get_mangeyun_wechat_account(subscription_id)
        if not account or not account.get("enabled"):
            return False
        try:
            events = self.client.list_events(subscription_id)
        except MangeyunAPIError:
            return False

        success = True
        for event in events:
            event_id = str(event.get("id") or "")
            if not event_id:
                success = False
                continue
            serialized = json.dumps(event, ensure_ascii=False)
            if not self.db.claim_mangeyun_wechat_event(subscription_id, event_id, serialized):
                continue
            sender = getattr(self.notifier, "send_bark", self.notifier.send)
            try:
                sent = sender(normalize_event(event), account["account_name"])
            except Exception:
                sent = False
            if not sent:
                self.db.release_mangeyun_wechat_event(subscription_id, event_id)
                success = False
                continue
            if not self.db.mark_mangeyun_wechat_event_sent(subscription_id, event_id):
                success = False
        return success

    def check_all_accounts(self) -> Tuple[int, int]:
        succeeded = failed = 0
        for account in self.db.get_mangeyun_wechat_accounts():
            if self.check_account(account["subscription_id"]):
                succeeded += 1
            else:
                failed += 1
        return succeeded, failed

    @staticmethod
    def is_in_monitoring_window(current_time: Optional[datetime] = None) -> bool:
        current_time = current_time or datetime.now(MONITOR_TIMEZONE)
        if current_time.tzinfo is None:
            current_time = current_time.replace(tzinfo=MONITOR_TIMEZONE)
        else:
            current_time = current_time.astimezone(MONITOR_TIMEZONE)
        return (
            current_time.weekday() < 5
            and WEEKDAY_MONITOR_START <= current_time.time() <= WEEKDAY_MONITOR_END
        )

    def check_due_accounts(self, now: Optional[float] = None, current_time: Optional[datetime] = None) -> int:
        now = time.time() if now is None else now
        accounts = self.db.get_mangeyun_wechat_accounts()
        if not accounts:
            return DEFAULT_INTERVAL_SECONDS
        shortest = DEFAULT_INTERVAL_SECONDS
        for account in accounts:
            interval = max(1, int(account.get("interval_seconds") or DEFAULT_INTERVAL_SECONDS))
            shortest = min(shortest, interval)
        if not self.is_in_monitoring_window(current_time):
            return shortest
        for account in accounts:
            interval = max(1, int(account.get("interval_seconds") or DEFAULT_INTERVAL_SECONDS))
            subscription_id = account["subscription_id"]
            if now - self._last_checked_at.get(subscription_id, float("-inf")) >= interval:
                self.check_account(subscription_id)
                self._last_checked_at[subscription_id] = now
        return shortest

    def monitor_forever(self) -> None:
        while True:
            time.sleep(self.check_due_accounts())


def _save_api_key(config: ConfigManager) -> int:
    api_key = getpass.getpass("曼格云 API Key: ").strip()
    if not api_key:
        print("❌ API Key 不能为空")
        return 1
    if not config.set_mangeyun_api_key(api_key):
        print("❌ API Key 保存失败")
        return 1
    print("✅ API Key 已保存")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="OpenWatch 曼格云公众号订阅监控")
    parser.add_argument("command", nargs="?", default="check", choices=["auth", "add", "list", "check", "monitor"])
    parser.add_argument("--subscription-id")
    parser.add_argument("--biz")
    parser.add_argument("--name")
    parser.add_argument("--interval", type=int, default=DEFAULT_INTERVAL_SECONDS)
    args = parser.parse_args(argv)

    db = DatabaseManager()
    config = ConfigManager(db)
    if args.command == "auth":
        return _save_api_key(config)
    if args.command == "list":
        for account in db.get_mangeyun_wechat_accounts(enabled_only=False):
            state = "启用" if account["enabled"] else "停用"
            print(f"{state} | {account['interval_seconds']} 秒 | {account['account_name']} | {account['subscription_id']}")
        return 0
    try:
        monitor = MangeyunWechatMonitor(db_manager=db, config_manager=config)
        if args.command == "add":
            if not args.subscription_id or not args.biz or not args.name:
                parser.error("add 需要 --subscription-id、--biz 和 --name")
            return 0 if monitor.add_account(args.subscription_id, args.biz, args.name, args.interval) else 1
        if args.command == "monitor":
            monitor.monitor_forever()
            return 0
        succeeded, failed = monitor.check_all_accounts()
        print(f"检查完成: 成功 {succeeded}，失败 {failed}")
        return 0 if failed == 0 else 1
    except MangeyunAPIError as error:
        print(f"❌ {error}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
