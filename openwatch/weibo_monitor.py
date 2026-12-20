"""微博公开账号新微博监控。"""

import html
import json
import re
import argparse
import asyncio
import time
import threading
from datetime import datetime
from html.parser import HTMLParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

from database import DatabaseManager
from notification import NotificationSender


class _TextExtractor(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts: List[str] = []

    def handle_starttag(self, tag: str, _attrs):
        if tag in {"br", "p", "div"}:
            self.parts.append("\n")

    def handle_data(self, data: str):
        self.parts.append(data)

    def text(self) -> str:
        return re.sub(r"\n{3,}", "\n\n", "".join(self.parts)).strip()


def _plain_text(value: Any) -> str:
    parser = _TextExtractor()
    parser.feed(str(value or ""))
    return html.unescape(parser.text())


def _format_weibo_time(value: Any) -> str:
    raw = str(value or "").strip()
    try:
        return datetime.strptime(raw, "%a %b %d %H:%M:%S %z %Y").strftime("%Y-%m-%d %H:%M:%S")
    except ValueError:
        return raw


def normalize_weibo_post(value: Dict[str, Any], uid: str, long_text: Optional[str] = None) -> Dict[str, Any]:
    post_id = str(value.get("id") or value.get("mid") or "").strip()
    bid = str(value.get("bid") or post_id).strip()
    images = []
    for picture in value.get("pics") or []:
        if isinstance(picture, dict):
            url = str((picture.get("large") or {}).get("url") or "").strip()
            if url:
                images.append(url)
    return {
        "post_id": post_id,
        "text": _plain_text(long_text if long_text else value.get("text")),
        "created_at": _format_weibo_time(value.get("created_at")),
        "url": f"https://weibo.com/{uid}/{bid}",
        "images": images,
    }


class WeiboMonitor:
    def __init__(self, db_manager: Optional[DatabaseManager] = None, notifier: Optional[NotificationSender] = None):
        self.db = db_manager or DatabaseManager()
        self.notifier = notifier or NotificationSender(db_manager=self.db)

    def add_account(self, uid: str, account_name: str, profile_url: str, interval_seconds: int = 300) -> bool:
        return self.db.add_weibo_account(uid, account_name, profile_url, interval_seconds)

    def process_snapshot(self, uid: str, posts: Any) -> Dict[str, Any]:
        account = self.db.get_weibo_account(uid)
        if not account or not account.get("enabled"):
            return {"ok": False, "reason": "unknown_or_disabled_account", "posts_sent": 0}
        if not isinstance(posts, list):
            return {"ok": False, "reason": "invalid_snapshot", "posts_sent": 0}
        clean = [item for item in posts if isinstance(item, dict) and str(item.get("post_id") or "").strip()]
        if not account.get("baseline_ready"):
            if not clean:
                return {"ok": False, "reason": "empty_posts", "posts_sent": 0}
            for item in clean:
                self.db.record_weibo_post_baseline(str(item["post_id"]), uid, json.dumps(item, ensure_ascii=False))
            self.db.mark_weibo_baseline_ready(uid)
            return {"ok": True, "posts_sent": 0, "baselined": True}
        posts_sent = 0
        success = True
        for item in reversed(clean):
            post_id = str(item["post_id"])
            payload = json.dumps(item, ensure_ascii=False)
            if not self.db.claim_weibo_post(post_id, uid, payload):
                continue
            if not self.notifier.send_weibo_post(item, account["account_name"]):
                self.db.release_weibo_post_claim(post_id, uid)
                success = False
                continue
            if self.db.mark_weibo_post_sent(post_id, uid):
                posts_sent += 1
            else:
                success = False
        return {"ok": success, "posts_sent": posts_sent}


class WeiboPollingService:
    def __init__(self, db: DatabaseManager, monitor: WeiboMonitor, collector):
        self.db = db
        self.monitor = monitor
        self.collector = collector
        self.next_due: Dict[str, float] = {}

    def run_due_once(self, now: Optional[float] = None) -> List[Dict[str, Any]]:
        now = time.time() if now is None else now
        results = []
        for account in self.db.get_weibo_accounts():
            uid = str(account["uid"])
            if now < self.next_due.get(uid, 0):
                continue
            self.next_due[uid] = now + max(30, int(account.get("interval_seconds") or 300))
            try:
                snapshot = asyncio.run(self.collector.collect_latest(account))
                result = self.monitor.process_snapshot(uid, snapshot["posts"])
                results.append({"uid": uid, "ok": bool(result.get("ok")), "posts": len(snapshot["posts"]), "posts_sent": int(result.get("posts_sent") or 0)})
            except Exception as error:
                results.append({"uid": uid, "ok": False, "reason": type(error).__name__})
        return results

    def run_forever(self) -> None:
        while True:
            for result in self.run_due_once():
                print(json.dumps({"weibo": result}, ensure_ascii=False), flush=True)
            time.sleep(1)


class WeiboExtensionCollector:
    """Dispatch due Weibo accounts to the logged-in Chrome extension."""

    def __init__(self, db: DatabaseManager, monitor: WeiboMonitor):
        self.db = db
        self.monitor = monitor
        self._last_dispatched: Dict[str, float] = {}
        self._status: Dict[str, Any] = {"state": "starting", "post_count": 0}
        self._lock = threading.RLock()

    def get_jobs(self, now: Optional[float] = None) -> List[Dict[str, str]]:
        now = time.time() if now is None else now
        jobs = []
        with self._lock:
            for account in self.db.get_weibo_accounts():
                uid = str(account["uid"])
                interval = max(30, int(account.get("interval_seconds") or 300))
                previous = self._last_dispatched.get(uid)
                if previous is not None and now - previous < interval:
                    continue
                self._last_dispatched[uid] = now
                jobs.append({
                    "uid": uid,
                    "account_name": str(account["account_name"]),
                    "profile_url": str(account["profile_url"]),
                })
        return jobs

    def submit_snapshot(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        uid = str(payload.get("uid") or "").strip()
        posts = payload.get("posts")
        if not uid or not isinstance(posts, list):
            return {"ok": False, "reason": "invalid_snapshot", "posts_sent": 0}
        result = self.monitor.process_snapshot(uid, posts)
        if not result.get("ok"):
            with self._lock:
                self._last_dispatched.pop(uid, None)
        return result

    def update_status(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        state = str(payload.get("state") or "").strip()
        try:
            post_count = max(0, int(payload.get("post_count", 0)))
        except (TypeError, ValueError):
            return {"ok": False, "reason": "invalid_status"}
        if state not in {"collected", "collection_failed", "snapshot_failed"}:
            return {"ok": False, "reason": "invalid_status"}
        with self._lock:
            self._status = {"state": state, "post_count": post_count}
        return {"ok": True}

    def get_status(self) -> Dict[str, Any]:
        with self._lock:
            return {"ok": True, **self._status}


class WeiboBridgeServer:
    """Local-only handoff between the Weibo Chrome extension and OpenWatch."""

    def __init__(self, collector: WeiboExtensionCollector, host: str = "127.0.0.1", port: int = 18768):
        self.collector = collector
        self.host = host
        self.port = port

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
                    self._send(200, {"ok": True, "service": "openwatch-weibo-extension"})
                elif path == "/weibo/jobs":
                    self._send(200, {"ok": True, "jobs": collector.get_jobs()})
                elif path == "/weibo/status":
                    self._send(200, collector.get_status())
                else:
                    self._send(404, {"ok": False, "reason": "not_found"})

            def do_POST(self):
                path = urlparse(self.path).path
                if path not in {"/weibo/snapshot", "/weibo/status"}:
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
                result = collector.submit_snapshot(payload) if path == "/weibo/snapshot" else collector.update_status(payload)
                self._send(200 if result.get("ok") else 422, result)

        ThreadingHTTPServer((self.host, self.port), Handler).serve_forever()


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="OpenWatch 微博公开账号监控")
    parser.add_argument("command", nargs="?", default="list", choices=["subscribe", "list", "monitor", "bridge"])
    parser.add_argument("--uid")
    parser.add_argument("--name", help="直接录入账号昵称，不打开浏览器采集基线；首次扩展快照会自动建立基线")
    parser.add_argument("--profile-url")
    parser.add_argument("--interval", type=int, default=30)
    args = parser.parse_args(argv)
    db = DatabaseManager()
    if args.command == "list":
        for account in db.get_weibo_accounts(enabled_only=False):
            print(f"{'启用' if account['enabled'] else '停用'} | {account['interval_seconds']} 秒 | {account['account_name']} | {account['uid']}")
        return 0
    if args.command == "bridge":
        WeiboBridgeServer(WeiboExtensionCollector(db, WeiboMonitor(db))).serve_forever()
        return 0

    monitor = WeiboMonitor(db)
    if args.command == "subscribe":
        if not args.uid or not args.profile_url:
            parser.error("subscribe 需要 --uid 与 --profile-url")
        if args.name:
            if not monitor.add_account(args.uid, args.name, args.profile_url, args.interval):
                raise RuntimeError("weibo_account_create_failed")
            print(json.dumps({"ok": True, "account_name": args.name, "baseline": "pending_first_snapshot"}, ensure_ascii=False))
            return 0
        from weibo_cdp_collector import WeiboCdpCollector
        collector = WeiboCdpCollector()
        snapshot = asyncio.run(collector.collect_latest({"uid": args.uid, "profile_url": args.profile_url}))
        name = snapshot["account_name"]
        if not name:
            raise RuntimeError("weibo_account_name_unavailable")
        if not monitor.add_account(args.uid, name, args.profile_url, args.interval):
            raise RuntimeError("weibo_account_create_failed")
        result = monitor.process_snapshot(args.uid, snapshot["posts"])
        print(json.dumps({"ok": bool(result.get("ok")), "account_name": name, "posts_baselined": len(snapshot["posts"])}, ensure_ascii=False))
        return 0 if result.get("ok") else 1
    from weibo_cdp_collector import WeiboCdpCollector
    collector = WeiboCdpCollector()
    WeiboPollingService(db, monitor, collector).run_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
