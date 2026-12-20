#!/usr/bin/env python3
"""Chrome 插件采集桥接服务。

本地服务只监听 127.0.0.1，负责给插件下发到期用户，并接收插件在真实
Chrome 环境里采集回来的帖子列表。
"""

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import urlparse

from database import DatabaseManager


class ExtensionCollector:
    """插件采集协调器。"""

    def __init__(self, db: DatabaseManager, monitor, log: Optional[Callable[[str], None]] = None):
        self.db = db
        self.monitor = monitor
        self.log = log or (lambda message: None)
        self._last_dispatched_by_user: Dict[str, float] = {}
        self._lock = threading.RLock()

    def _frequency_interval_seconds(self, monitor_frequency: str) -> int:
        return 30 if monitor_frequency == "high" else 60

    def _release_dispatch(self, user_code: str) -> None:
        """释放一次失败派发，让插件下一轮可以尽快重试该用户。"""
        with self._lock:
            self._last_dispatched_by_user.pop(user_code, None)

    def get_jobs(self, now: Optional[float] = None) -> List[Dict[str, Any]]:
        """返回当前到期需要插件采集的用户。"""
        now = time.time() if now is None else now
        jobs = []

        with self._lock:
            for user in self.db.get_all_users(enabled_only=True):
                user_code = user.get("user_code")
                if not user_code:
                    continue

                interval = self._frequency_interval_seconds(user.get("monitor_frequency", "low"))
                last_dispatched_at = self._last_dispatched_by_user.get(user_code)
                if last_dispatched_at is not None and now - last_dispatched_at < interval:
                    continue

                self._last_dispatched_by_user[user_code] = now
                jobs.append({
                    "user_code": user_code,
                    "user_name": user.get("user_name") or user_code,
                    "monitor_frequency": user.get("monitor_frequency", "low"),
                    "last_seen_post_id": user.get("last_seen_post_id"),
                    "last_sent_post_id": user.get("last_sent_post_id"),
                    "page_size": 20,
                })

        if jobs:
            self.log(f"📡 插件采集任务: {len(jobs)} 个用户")
        return jobs

    def submit_posts(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """接收插件采集结果并交给 Monitor 去重/通知。"""
        user_code = str(payload.get("user_code") or "").strip()
        if not user_code:
            return {"ok": False, "sent": 0, "failed": 0, "reason": "missing_user_code"}

        status = payload.get("status", "ok")
        if status != "ok":
            reason = payload.get("reason") or payload.get("error") or status
            self.log(f"⚠️  插件采集失败: {user_code} {reason}")
            self._release_dispatch(user_code)
            return {"ok": False, "sent": 0, "failed": 0, "reason": reason}

        contents = payload.get("contents")
        if not isinstance(contents, list):
            self._release_dispatch(user_code)
            return {"ok": False, "sent": 0, "failed": 0, "reason": "invalid_contents"}

        return self.monitor.process_collected_posts(
            user_code,
            contents,
            source="extension",
        )

    def submit_status(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """记录插件端状态，便于不打开 Chrome DevTools 也能诊断。"""
        state = str(payload.get("state") or "unknown")
        message = str(payload.get("message") or "").strip()
        due_jobs = payload.get("dueJobs")
        suffix = f"，任务数: {due_jobs}" if due_jobs is not None else ""
        if message:
            self.log(f"📡 插件状态: {state} - {message}{suffix}")
        else:
            self.log(f"📡 插件状态: {state}{suffix}")
        return {"ok": True}


class ExtensionBridgeServer:
    """localhost HTTP 服务。"""

    def __init__(self, collector: ExtensionCollector, host: str = "127.0.0.1", port: int = 18765):
        self.collector = collector
        self.host = host
        self.port = port
        self.httpd: Optional[ThreadingHTTPServer] = None
        self.thread: Optional[threading.Thread] = None

    def start(self) -> None:
        if self.httpd:
            return

        collector = self.collector

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):  # noqa: A002
                return

            def _send_json(self, status: int, payload: Dict[str, Any]) -> None:
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Headers", "Content-Type")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                self.end_headers()
                self.wfile.write(body)

            def do_OPTIONS(self):
                self._send_json(200, {"ok": True})

            def do_GET(self):
                path = urlparse(self.path).path
                if path == "/health":
                    self._send_json(200, {"ok": True, "service": "ths-monitor-extension"})
                    return
                if path == "/extension/jobs":
                    self._send_json(200, {"ok": True, "jobs": collector.get_jobs()})
                    return
                self._send_json(404, {"ok": False, "reason": "not_found"})

            def do_POST(self):
                path = urlparse(self.path).path
                if path not in ("/extension/posts", "/extension/status"):
                    self._send_json(404, {"ok": False, "reason": "not_found"})
                    return

                try:
                    content_length = int(self.headers.get("Content-Length", "0"))
                    if content_length <= 0 or content_length > 1024 * 1024:
                        self._send_json(400, {"ok": False, "reason": "invalid_body_size"})
                        return
                    raw_body = self.rfile.read(content_length)
                    payload = json.loads(raw_body.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
                    self._send_json(400, {"ok": False, "reason": "invalid_json"})
                    return

                if path == "/extension/status":
                    result = collector.submit_status(payload)
                else:
                    result = collector.submit_posts(payload)
                self._send_json(200 if result.get("ok") else 422, result)

        self.httpd = ThreadingHTTPServer((self.host, self.port), Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def stop(self) -> None:
        if not self.httpd:
            return
        self.httpd.shutdown()
        self.httpd.server_close()
        if self.thread:
            self.thread.join(timeout=5)
        self.httpd = None
        self.thread = None
