#!/usr/bin/env python3
"""网易小蜜蜂公开账号更新监控。"""

import json
import time
import argparse
from typing import Any, Dict, List, Optional, Tuple

import requests

from database import DatabaseManager
from notification import NotificationSender


PROFILE_URL_TEMPLATE = "https://m.mifengs.com/profile/{user_id}.html"
API_URL = "https://api.mifengs.com/worklife/api/v1/ugc/h5/list"
DEFAULT_INTERVAL_SECONDS = 120


def _timestamp(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def select_latest_record(payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """从公开列表响应中选出最新的非置顶记录。"""
    data = payload.get("data")
    if not isinstance(data, dict):
        return None

    pinned = {str(docid) for docid in data.get("pinnedRecommendIdList") or [] if docid is not None}
    records = [
        record
        for record in data.get("dataList") or []
        if isinstance(record, dict)
        and record.get("docid")
        and str(record.get("docid")) not in pinned
    ]
    if not records:
        return None
    return max(records, key=lambda record: _timestamp(record.get("timestamp")))


def _image_urls(images: Any) -> List[str]:
    urls = []
    for image in images or []:
        if isinstance(image, str) and image:
            urls.append(image)
        elif isinstance(image, dict):
            url = image.get("url") or image.get("imageUrl") or image.get("originalUrl")
            if isinstance(url, str) and url:
                urls.append(url)
    return urls


def normalize_record(record: Dict[str, Any], user_id: str) -> Dict[str, Any]:
    """转为 NotificationSender 可消费的既有帖子结构。"""
    docid = str(record["docid"])
    full_content = str(record.get("title") or record.get("recTitle") or "")
    display_title = str(record.get("recTitle") or full_content)
    return {
        "info": {
            "id": docid,
            "ctime": _timestamp(record.get("timestamp")),
            "jump_url": PROFILE_URL_TEMPLATE.format(user_id=user_id),
        },
        "abstract": {"content": full_content},
        "title": {"content": display_title},
        "image": {"urls": _image_urls(record.get("images"))},
    }


class MifengsMonitor:
    """轮询网易小蜜蜂公开 JSON 接口，并复用既有通知发送器。"""

    def __init__(
        self,
        db_manager: Optional[DatabaseManager] = None,
        notifier: Optional[NotificationSender] = None,
        session: Optional[requests.Session] = None,
    ):
        self.db = db_manager or DatabaseManager()
        self.notifier = notifier or NotificationSender(db_manager=self.db)
        self.session = session or requests.Session()
        self._last_checked_at: Dict[str, float] = {}

    def _fetch_payload(self, user_id: str) -> Optional[Dict[str, Any]]:
        try:
            response = self.session.get(
                API_URL,
                params={"userId": user_id, "cursor": "", "status": 2, "from": "homePage"},
                headers={"Accept": "application/json, text/plain, */*"},
                timeout=10,
            )
        except requests.RequestException:
            return None
        if response.status_code != 200:
            return None
        try:
            payload = response.json()
        except ValueError:
            return None
        if not isinstance(payload, dict) or payload.get("code") != 0:
            return None
        return payload

    @staticmethod
    def _user_name(record: Optional[Dict[str, Any]], fallback: str) -> str:
        read_agent = ((record or {}).get("recInfo") or {}).get("readAgent") or {}
        nick = read_agent.get("nick")
        return str(nick).strip() if nick else fallback

    def add_user(self, user_id: str, user_name: Optional[str] = None) -> bool:
        user_id = (user_id or "").strip()
        if not user_id.isdigit():
            return False
        if self.db.get_mifengs_user(user_id):
            return True

        payload = self._fetch_payload(user_id)
        if payload is None:
            return False
        record = select_latest_record(payload)
        name = (user_name or self._user_name(record, user_id)).strip()
        if not self.db.add_mifengs_user(user_id, name, DEFAULT_INTERVAL_SECONDS):
            return False
        if record:
            self.db.update_mifengs_user_state(user_id, str(record["docid"]))
        return True

    def check_user(self, user_id: str) -> bool:
        user = self.db.get_mifengs_user(user_id)
        if not user or not user.get("enabled"):
            return False
        payload = self._fetch_payload(user_id)
        if payload is None:
            return False
        record = select_latest_record(payload)
        if not record:
            return True

        docid = str(record["docid"])
        if docid == user.get("last_seen_docid"):
            return True
        if not user.get("last_seen_docid"):
            return self.db.update_mifengs_user_state(user_id, docid)
        post = normalize_record(record, user_id)
        post_data = json.dumps(post, ensure_ascii=False)
        if not self.db.claim_mifengs_post(docid, user_id, user["user_name"], post_data):
            return self.db.update_mifengs_user_state(user_id, docid)
        if not self.notifier.send(post, user["user_name"]):
            self.db.release_mifengs_post_claim(docid, user_id)
            return False
        if not self.db.mark_mifengs_post_sent(docid, user_id):
            return False
        return self.db.update_mifengs_user_state(user_id, docid)

    def check_all_users(self) -> Tuple[int, int]:
        succeeded = 0
        failed = 0
        for user in self.db.get_mifengs_users():
            if self.check_user(user["user_id"]):
                succeeded += 1
            else:
                failed += 1
        return succeeded, failed

    def check_due_users(self, now: Optional[float] = None) -> int:
        """仅检测到期账号，并返回下一次循环所需的最短间隔。"""
        now = time.time() if now is None else now
        users = self.db.get_mifengs_users()
        if not users:
            return DEFAULT_INTERVAL_SECONDS

        shortest_interval = DEFAULT_INTERVAL_SECONDS
        for user in users:
            user_id = user["user_id"]
            try:
                interval = max(1, int(user.get("interval_seconds") or DEFAULT_INTERVAL_SECONDS))
            except (TypeError, ValueError):
                interval = DEFAULT_INTERVAL_SECONDS
            shortest_interval = min(shortest_interval, interval)
            if now - self._last_checked_at.get(user_id, float("-inf")) < interval:
                continue
            self.check_user(user_id)
            self._last_checked_at[user_id] = now

        return shortest_interval

    def monitor_forever(self) -> None:
        while True:
            time.sleep(self.check_due_users())


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="OpenWatch 网易小蜜蜂公开账号监控")
    parser.add_argument("command", nargs="?", default="check", choices=["check", "monitor", "list", "add"])
    parser.add_argument("--user-id", help="网易小蜜蜂用户 ID")
    parser.add_argument("--user-name", help="账号昵称；省略时从公开列表响应读取")
    args = parser.parse_args(argv)

    monitor = MifengsMonitor()
    if args.command == "add":
        if not args.user_id:
            parser.error("add 命令需要 --user-id")
        return 0 if monitor.add_user(args.user_id, args.user_name) else 1
    if args.command == "list":
        for user in monitor.db.get_mifengs_users(enabled_only=False):
            print(f"{user['user_id']} | {user['user_name']} | {'启用' if user['enabled'] else '禁用'}")
        return 0
    if args.command == "monitor":
        monitor.monitor_forever()
        return 0

    succeeded, failed = monitor.check_all_users()
    print(f"检查完成: 成功 {succeeded}，失败 {failed}")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
