#!/usr/bin/env python3
"""小红书账号监控的本机状态与投递逻辑。

小红书页面与接口只由已登录 Chrome 扩展访问；本模块只处理扩展送到
127.0.0.1 的去敏快照、基线、去重与 Bark 投递。
"""

import argparse
import asyncio
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, Iterable, List, Optional
from urllib.parse import urlparse

from database import DatabaseManager
from notification import NotificationSender
from xhs_cdp_collector import XhsCdpCollector


DEFAULT_INTERVAL_SECONDS = 300
MAX_LATEST_NOTES = 2
MAX_ALERT_AGE_SECONDS = 24 * 60 * 60


class XhsMonitor:
    def __init__(self, db_manager: Optional[DatabaseManager] = None, notifier: Optional[NotificationSender] = None):
        self.db = db_manager or DatabaseManager()
        self.notifier = notifier or NotificationSender(db_manager=self.db)

    def add_account(self, user_id: str, red_id: str, account_name: str, profile_url: str, interval_seconds: int = DEFAULT_INTERVAL_SECONDS) -> bool:
        return self.db.add_xhs_account(user_id, red_id, account_name, profile_url, interval_seconds)

    def baseline_current_snapshot(self, user_id: str, notes: Any, comments: Any) -> Dict[str, Any]:
        """Record the currently visible XHS state without sending historical alerts."""
        account = self.db.get_xhs_account(user_id)
        if not account:
            return {"ok": False, "reason": "unknown_account", "notes_baselined": 0, "comments_baselined": 0}
        if not isinstance(notes, list) or not isinstance(comments, list):
            return {"ok": False, "reason": "invalid_snapshot", "notes_baselined": 0, "comments_baselined": 0}
        clean_notes = [item for item in notes if self._valid_note(item)]
        clean_comments = [item for item in comments if self._valid_author_top_level_comment(item, user_id)]
        if not clean_notes:
            return {"ok": False, "reason": "empty_notes", "notes_baselined": 0, "comments_baselined": 0}
        notes_baselined = comments_baselined = 0
        for item in clean_notes:
            serialized = json.dumps(item, ensure_ascii=False)
            self.db.enrich_xhs_note_data(str(item["note_id"]), user_id, serialized)
            if self.db.record_xhs_note_baseline(str(item["note_id"]), user_id, serialized):
                notes_baselined += 1
        for item in clean_comments:
            if self.db.record_xhs_comment_baseline(
                str(item["comment_id"]), user_id, str(item["note_id"]), json.dumps(item, ensure_ascii=False),
            ):
                comments_baselined += 1
        self.db.mark_xhs_baseline_ready(user_id)
        return {"ok": True, "notes_baselined": notes_baselined, "comments_baselined": comments_baselined}

    def notify_login_required(self, user_id: str) -> bool:
        account = self.db.get_xhs_account(user_id)
        return bool(account and self.notifier.send_xhs_login_required(account["account_name"]))

    @staticmethod
    def _valid_note(value: Any) -> bool:
        return isinstance(value, dict) and bool(str(value.get("note_id") or "").strip())

    @staticmethod
    def _valid_author_top_level_comment(value: Any, user_id: str) -> bool:
        return (
            isinstance(value, dict)
            and bool(str(value.get("comment_id") or "").strip())
            and bool(str(value.get("note_id") or "").strip())
            and str(value.get("user_id") or "") == user_id
            and value.get("is_top_level", True) is not False
        )

    @staticmethod
    def _latest_notes(notes: List[Dict[str, Any]], limit: int = MAX_LATEST_NOTES) -> List[Dict[str, Any]]:
        """Only the newest notes are monitored; older snapshot entries are history."""
        def published_at(item: Dict[str, Any]) -> int:
            try:
                return int(item.get("published_at") or 0)
            except (TypeError, ValueError):
                return 0
        ordered = sorted(enumerate(notes), key=lambda pair: (-published_at(pair[1]), pair[0]))
        return [item for _index, item in ordered[:limit]]

    @staticmethod
    def _is_recent(item: Dict[str, Any], key: str, now: float) -> bool:
        """Unseen items older than the alert window are history and stay silent."""
        try:
            created_at = float(item.get(key) or 0)
        except (TypeError, ValueError):
            return False
        if created_at <= 0:
            return False
        if created_at > 1e11:
            created_at /= 1000.0
        return now - created_at <= MAX_ALERT_AGE_SECONDS

    @staticmethod
    def _sort(items: Iterable[Dict[str, Any]], key: str) -> List[Dict[str, Any]]:
        def value(item: Dict[str, Any]) -> int:
            try:
                return int(item.get(key) or 0)
            except (TypeError, ValueError):
                return 0
        return sorted(items, key=value)

    def process_snapshot(self, user_id: str, notes: Any, comments: Any, now: Optional[float] = None) -> Dict[str, Any]:
        account = self.db.get_xhs_account(user_id)
        if not account or not account.get("enabled"):
            return {"ok": False, "reason": "unknown_or_disabled_account", "notes_sent": 0, "comments_sent": 0}
        if not isinstance(notes, list) or not isinstance(comments, list):
            return {"ok": False, "reason": "invalid_snapshot", "notes_sent": 0, "comments_sent": 0}

        clean_notes = self._latest_notes([item for item in notes if self._valid_note(item)])
        latest_note_ids = {str(item["note_id"]) for item in clean_notes}
        clean_comments = [
            item for item in comments
            if self._valid_author_top_level_comment(item, user_id)
            and str(item.get("note_id") or "") in latest_note_ids
        ]
        if not account.get("baseline_ready"):
            if not clean_notes:
                return {"ok": False, "reason": "empty_notes", "notes_sent": 0, "comments_sent": 0}
            for item in clean_notes:
                self.db.record_xhs_note_baseline(item["note_id"], user_id, json.dumps(item, ensure_ascii=False))
            for item in clean_comments:
                self.db.record_xhs_comment_baseline(item["comment_id"], user_id, item["note_id"], json.dumps(item, ensure_ascii=False))
            self.db.mark_xhs_baseline_ready(user_id)
            return {"ok": True, "notes_sent": 0, "comments_sent": 0, "baselined": True}

        now = time.time() if now is None else now
        notes_sent = comments_sent = 0
        success = True
        for item in self._sort(clean_notes, "published_at"):
            note_id = str(item["note_id"])
            serialized = json.dumps(item, ensure_ascii=False)
            if not self._is_recent(item, "published_at", now):
                self.db.enrich_xhs_note_data(note_id, user_id, serialized)
                self.db.record_xhs_note_baseline(note_id, user_id, serialized)
                continue
            if not self.db.claim_xhs_note(note_id, user_id, serialized):
                self.db.enrich_xhs_note_data(note_id, user_id, serialized)
                continue
            if not self.notifier.send_xhs_note(item, account["account_name"]):
                self.db.release_xhs_note_claim(note_id, user_id)
                success = False
                continue
            if self.db.mark_xhs_note_sent(note_id, user_id):
                notes_sent += 1
            else:
                success = False

        for item in self._sort(clean_comments, "created_at"):
            comment_id = str(item["comment_id"])
            serialized = json.dumps(item, ensure_ascii=False)
            if not self._is_recent(item, "created_at", now):
                self.db.record_xhs_comment_baseline(comment_id, user_id, str(item["note_id"]), serialized)
                continue
            if not self.db.claim_xhs_comment(comment_id, user_id, str(item["note_id"]), serialized):
                continue
            if not self.notifier.send_xhs_author_comment(item, account["account_name"]):
                self.db.release_xhs_comment_claim(comment_id, user_id)
                success = False
                continue
            if self.db.mark_xhs_comment_sent(comment_id, user_id):
                comments_sent += 1
            else:
                success = False

        return {"ok": success, "notes_sent": notes_sent, "comments_sent": comments_sent}


class XhsCdpPollingService:
    """Poll the locally logged-in Chrome without navigating target pages."""

    def __init__(self, db: DatabaseManager, monitor: XhsMonitor, collector: Optional[XhsCdpCollector] = None):
        self.db = db
        self.monitor = monitor
        self.collector = collector or XhsCdpCollector()
        self._next_due: Dict[str, float] = {}

    @staticmethod
    def _login_alert_key(user_id: str) -> str:
        return f"xhs_login_alerted:{user_id}"

    @staticmethod
    def _requires_login(error: Exception) -> bool:
        reason = str(error)
        return reason in {
            "xhs_login_session_missing", "xhs_login_session_expired", "xhs_target_profile_not_open",
            "xhs_http_401", "xhs_http_403",
        }

    def run_due_once(self, now: Optional[float] = None) -> List[Dict[str, Any]]:
        now = time.time() if now is None else now
        results = []
        for account in self.db.get_xhs_accounts():
            user_id = str(account["user_id"])
            if now < self._next_due.get(user_id, 0):
                continue
            interval = max(30, int(account.get("interval_seconds") or DEFAULT_INTERVAL_SECONDS))
            self._next_due[user_id] = now + interval
            try:
                snapshot = asyncio.run(self.collector.collect_latest_two(account))
                result = self.monitor.process_snapshot(user_id, snapshot["notes"], snapshot["comments"])
                self.db.delete_config(self._login_alert_key(user_id))
                results.append({
                    "user_id": user_id,
                    "ok": bool(result.get("ok")),
                    "notes": len(snapshot["notes"]),
                    "author_top_level_comments": len(snapshot["comments"]),
                    "notes_sent": int(result.get("notes_sent") or 0),
                    "comments_sent": int(result.get("comments_sent") or 0),
                })
            except Exception as error:
                login_required = self._requires_login(error)
                alerted = self.db.get_config(self._login_alert_key(user_id)) == "1"
                if login_required and not alerted and self.monitor.notify_login_required(user_id):
                    self.db.set_config(self._login_alert_key(user_id), "1")
                reason = str(error).strip() or type(error).__name__
                results.append({
                    "user_id": user_id,
                    "ok": False,
                    "reason": "login_required" if login_required else reason,
                })
        return results

    def run_forever(self) -> None:
        while True:
            for result in self.run_due_once():
                print(json.dumps({"xhs": result}, ensure_ascii=False), flush=True)
            time.sleep(1)


class XhsExtensionCollector:
    """把到期账号交给 Chrome，并只接收不含会话信息的内容快照。"""

    def __init__(self, db: DatabaseManager, monitor: XhsMonitor):
        self.db = db
        self.monitor = monitor
        self._last_dispatched: Dict[str, float] = {}
        self._status: Dict[str, Any] = {"state": "starting", "note_count": 0, "comment_count": 0}
        self._lock = threading.RLock()

    def get_jobs(self, now: Optional[float] = None) -> List[Dict[str, str]]:
        now = time.time() if now is None else now
        jobs = []
        with self._lock:
            for account in self.db.get_xhs_accounts():
                user_id = account["user_id"]
                interval = max(1, int(account.get("interval_seconds") or DEFAULT_INTERVAL_SECONDS))
                previous = self._last_dispatched.get(user_id)
                if previous is not None and now - previous < interval:
                    continue
                self._last_dispatched[user_id] = now
                jobs.append({
                    "user_id": user_id,
                    "account_name": account["account_name"],
                    "profile_url": account["profile_url"],
                })
        return jobs

    def submit_snapshot(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        user_id = str(payload.get("user_id") or "").strip()
        notes = payload.get("notes")
        comments = payload.get("comments")
        if not user_id or not isinstance(notes, list) or not isinstance(comments, list):
            return {"ok": False, "reason": "invalid_snapshot", "notes_sent": 0, "comments_sent": 0}
        result = self.monitor.process_snapshot(user_id, notes, comments)
        if not result.get("ok"):
            with self._lock:
                self._last_dispatched.pop(user_id, None)
        return result

    def submit_status(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        def count(value: Any) -> int:
            try:
                return max(0, int(value))
            except (TypeError, ValueError):
                return 0
        with self._lock:
            status = {
                "state": str(payload.get("state") or "unknown")[:64],
                "note_count": count(payload.get("note_count")),
                "comment_count": count(payload.get("comment_count")),
            }
            for key in (
                "response_note_count",
                "dom_note_count",
                "detail_response_count",
                "detail_matched_count",
                "detail_body_count",
                "html_note_count",
                "html_body_count",
            ):
                if key in payload:
                    status[key] = count(payload.get(key))
                elif key in self._status:
                    status[key] = self._status[key]
            self._status = status
            return dict(self._status)

    def get_status(self) -> Dict[str, Any]:
        with self._lock:
            return dict(self._status)


class XhsBridgeServer:
    """仅绑定 localhost 的 Chrome 扩展桥接服务。"""

    def __init__(self, collector: XhsExtensionCollector, host: str = "127.0.0.1", port: int = 18767):
        self.collector = collector
        self.host = host
        self.port = port
        self.httpd: Optional[ThreadingHTTPServer] = None

    def serve_forever(self) -> None:
        collector = self.collector

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, _format, *_args):
                return

            def _send(self, status: int, data: Dict[str, Any]) -> None:
                body = json.dumps(data, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Headers", "Content-Type")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                self.end_headers()
                self.wfile.write(body)

            def do_OPTIONS(self):
                self._send(200, {"ok": True})

            def do_GET(self):
                path = urlparse(self.path).path
                if path == "/health":
                    self._send(200, {"ok": True, "service": "openwatch-xhs-extension"})
                elif path == "/xhs/jobs":
                    self._send(200, {"ok": True, "jobs": collector.get_jobs()})
                elif path == "/xhs/status":
                    self._send(200, {"ok": True, **collector.get_status()})
                else:
                    self._send(404, {"ok": False, "reason": "not_found"})

            def do_POST(self):
                path = urlparse(self.path).path
                if path not in ("/xhs/snapshot", "/xhs/status"):
                    self._send(404, {"ok": False, "reason": "not_found"})
                    return
                try:
                    size = int(self.headers.get("Content-Length", "0"))
                    if size <= 0 or size > 2 * 1024 * 1024:
                        raise ValueError
                    payload = json.loads(self.rfile.read(size).decode("utf-8"))
                except (UnicodeDecodeError, ValueError, json.JSONDecodeError):
                    self._send(400, {"ok": False, "reason": "invalid_json"})
                    return
                result = collector.submit_status(payload) if path == "/xhs/status" else collector.submit_snapshot(payload)
                self._send(200 if result.get("ok") else 422, result)

        self.httpd = ThreadingHTTPServer((self.host, self.port), Handler)
        self.httpd.serve_forever()

    def stop(self) -> None:
        if self.httpd:
            self.httpd.shutdown()
            self.httpd.server_close()
            self.httpd = None


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="OpenWatch 小红书 Chrome 登录态监控")
    parser.add_argument("command", nargs="?", default="list", choices=["add", "list", "monitor", "probe", "baseline", "bridge"])
    parser.add_argument("--user-id")
    parser.add_argument("--red-id", default="")
    parser.add_argument("--name")
    parser.add_argument("--profile-url")
    parser.add_argument("--interval", type=int, default=DEFAULT_INTERVAL_SECONDS)
    parser.add_argument("--port", type=int, default=18767)
    args = parser.parse_args(argv)
    db = DatabaseManager()
    if args.command == "add":
        if not args.user_id or not args.name or not args.profile_url:
            parser.error("add 需要 --user-id、--name、--profile-url")
        return 0 if XhsMonitor(db).add_account(args.user_id, args.red_id, args.name, args.profile_url, args.interval) else 1
    if args.command == "list":
        for account in db.get_xhs_accounts(enabled_only=False):
            state = "启用" if account["enabled"] else "停用"
            print(f"{state} | {account['interval_seconds']} 秒 | {account['account_name']} | {account['user_id']}")
        return 0
    if args.command == "probe":
        user_id = str(args.user_id or "").strip()
        account = db.get_xhs_account(user_id) if user_id else None
        if not account:
            parser.error("probe 需要已有账号的 --user-id")
        result = asyncio.run(XhsCdpCollector().collect_latest_two(account))
        print(json.dumps({
            "ok": True,
            "note_count": len(result["notes"]),
            "body_lengths": [len(note["desc"]) for note in result["notes"]],
            "author_top_level_comment_count": len(result["comments"]),
            "comment_pages_checked": result["comment_pages_checked"],
        }, ensure_ascii=False))
        return 0
    if args.command == "baseline":
        user_id = str(args.user_id or "").strip()
        account = db.get_xhs_account(user_id) if user_id else None
        if not account:
            parser.error("baseline 需要已有账号的 --user-id")
        snapshot = asyncio.run(XhsCdpCollector().collect_latest_two(account))
        result = XhsMonitor(db).baseline_current_snapshot(user_id, snapshot["notes"], snapshot["comments"])
        print(json.dumps(result, ensure_ascii=False))
        return 0 if result["ok"] else 1
    if args.command == "bridge":
        XhsBridgeServer(XhsExtensionCollector(db, XhsMonitor(db)), port=args.port).serve_forever()
        return 0
    XhsCdpPollingService(db, XhsMonitor(db)).run_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
