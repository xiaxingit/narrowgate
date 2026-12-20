#!/usr/bin/env python3
"""抖音公开账号视频监控。

抖音页面与接口只由已登录 Chrome 扩展访问；本模块接收扩展送到 127.0.0.1 的
去敏快照，完成基线、去重与即时推送，并由桥接进程内的后台线程异步执行
视频文字提炼与 AI 观点总结，结果回填 SQLite 后补发通知。
"""

import argparse
import getpass
import json
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Optional
from urllib.parse import quote, urlparse

from config_manager import ConfigManager
from database import DatabaseManager
from notification import NotificationSender


DEFAULT_INTERVAL_SECONDS = 300
MAX_ALERT_AGE_SECONDS = 24 * 60 * 60
DEFAULT_PORT = 18769
LOGIN_REASONS = {"douyin_login_session_missing", "douyin_login_session_expired", "login_required"}
STATUS_STATES = {"collected", "collection_failed", "login_required", "snapshot_failed"}
NON_SECRET_CONFIG_KEYS = ("douyin_llm_base_url", "douyin_llm_model", "douyin_asr_model")
SEC_UID_PATTERN = re.compile(r"^[A-Za-z0-9_=\-]{4,200}$")
USER_PATH_PATTERN = re.compile(r"/user/([A-Za-z0-9_=\-]{4,200})")


def normalize_sec_uid(value: Any) -> str:
    """从主页链接或裸 sec_uid 中取出 sec_uid，丢弃全部查询参数。"""
    raw = str(value or "").strip()
    if not raw:
        return ""
    if raw.startswith("http://") or raw.startswith("https://") or "/user/" in raw:
        match = USER_PATH_PATTERN.search(urlparse(raw).path)
        return match.group(1) if match else ""
    return raw if SEC_UID_PATTERN.match(raw) else ""


class DouyinMonitor:
    def __init__(self, db_manager: Optional[DatabaseManager] = None, notifier: Optional[NotificationSender] = None):
        self.db = db_manager or DatabaseManager()
        self.notifier = notifier or NotificationSender(db_manager=self.db)

    @staticmethod
    def profile_url(sec_uid: str) -> str:
        return f"https://www.douyin.com/user/{quote(sec_uid, safe='')}"

    @staticmethod
    def video_url(aweme_id: str) -> str:
        return f"https://www.douyin.com/video/{aweme_id}"

    def add_account(self, sec_uid: str, account_name: str, profile_url: str = "", interval_seconds: int = DEFAULT_INTERVAL_SECONDS) -> bool:
        normalized = normalize_sec_uid(sec_uid) or normalize_sec_uid(profile_url)
        name = str(account_name or "").strip()
        if not normalized or not name:
            return False
        return self.db.add_douyin_account(normalized, name, self.profile_url(normalized), interval_seconds)

    def notify_login_required(self, sec_uid: str) -> bool:
        account = self.db.get_douyin_account(sec_uid)
        return bool(account and self.notifier.send_douyin_login_required(account["account_name"]))

    @staticmethod
    def _valid_video(value: Any) -> bool:
        return isinstance(value, dict) and bool(str(value.get("aweme_id") or "").strip())

    @staticmethod
    def _is_recent(item: Dict[str, Any], key: str, now: float) -> bool:
        """超过提醒窗口的未提醒内容视为历史，只记基线不推送。"""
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
    def _sort(items: List[Dict[str, Any]], key: str) -> List[Dict[str, Any]]:
        def value(item: Dict[str, Any]) -> float:
            try:
                return float(item.get(key) or 0)
            except (TypeError, ValueError):
                return 0.0
        return sorted(items, key=value)

    def process_snapshot(self, sec_uid: str, items: Any, now: Optional[float] = None) -> Dict[str, Any]:
        sec_uid = str(sec_uid or "").strip()
        account = self.db.get_douyin_account(sec_uid)
        if not account or not account.get("enabled"):
            return {"ok": False, "reason": "unknown_or_disabled_account", "videos_sent": 0}
        if not isinstance(items, list):
            return {"ok": False, "reason": "invalid_snapshot", "videos_sent": 0}
        clean: List[Dict[str, Any]] = []
        seen = set()
        for item in items:
            if not self._valid_video(item):
                continue
            aweme_id = str(item["aweme_id"]).strip()
            if aweme_id in seen:
                continue
            seen.add(aweme_id)
            clean.append(item)
        if not account.get("baseline_ready"):
            if not clean:
                return {"ok": False, "reason": "empty_items", "videos_sent": 0}
            for item in clean:
                self.db.record_douyin_video_baseline(str(item["aweme_id"]).strip(), sec_uid, json.dumps(item, ensure_ascii=False))
            self.db.mark_douyin_baseline_ready(sec_uid)
            return {"ok": True, "videos_sent": 0, "baselined": True}

        now = time.time() if now is None else now
        videos_sent = 0
        success = True
        for item in self._sort(clean, "create_time"):
            aweme_id = str(item["aweme_id"]).strip()
            serialized = json.dumps(item, ensure_ascii=False)
            if not self._is_recent(item, "create_time", now):
                self.db.record_douyin_video_baseline(aweme_id, sec_uid, serialized)
                continue
            if not self.db.claim_douyin_video(aweme_id, sec_uid, serialized):
                continue
            if not self.notifier.send_douyin_video(item, account["account_name"]):
                self.db.release_douyin_video_claim(aweme_id, sec_uid)
                success = False
                continue
            if self.db.mark_douyin_video_sent(aweme_id, sec_uid):
                self.db.enqueue_douyin_analysis(aweme_id, sec_uid)
                videos_sent += 1
            else:
                success = False
        return {"ok": success, "videos_sent": videos_sent}


class DouyinExtensionCollector:
    """把到期账号交给 Chrome，并只接收不含会话信息的内容快照。"""

    def __init__(self, db: DatabaseManager, monitor: DouyinMonitor, log=None):
        self.db = db
        self.monitor = monitor
        self.log = log or (lambda message: None)
        self._last_dispatched: Dict[str, float] = {}
        self._status: Dict[str, Any] = {"state": "starting", "item_count": 0}
        self._lock = threading.RLock()

    @staticmethod
    def _login_alert_key(sec_uid: str) -> str:
        return f"douyin_login_alerted:{sec_uid}"

    def get_jobs(self, now: Optional[float] = None) -> List[Dict[str, str]]:
        now = time.time() if now is None else now
        jobs = []
        with self._lock:
            for account in self.db.get_douyin_accounts():
                sec_uid = str(account["sec_uid"])
                interval = max(30, int(account.get("interval_seconds") or DEFAULT_INTERVAL_SECONDS))
                previous = self._last_dispatched.get(sec_uid)
                if previous is not None and now - previous < interval:
                    continue
                self._last_dispatched[sec_uid] = now
                jobs.append({
                    "sec_uid": sec_uid,
                    "account_name": str(account["account_name"]),
                    "profile_url": str(account["profile_url"]),
                })
        if jobs:
            self.log(f"📡 抖音采集任务: {len(jobs)} 个账号")
        return jobs

    def submit_snapshot(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        sec_uid = str(payload.get("sec_uid") or "").strip()
        if not sec_uid:
            return {"ok": False, "reason": "missing_sec_uid", "videos_sent": 0}
        status = str(payload.get("status") or "ok").strip() or "ok"
        reason = str(payload.get("reason") or "").strip()[:160]
        if status != "ok":
            with self._lock:
                self._last_dispatched.pop(sec_uid, None)
            self.log(f"⚠️  抖音采集失败: {sec_uid} {reason or status}")
            if status == "login_required" or reason in LOGIN_REASONS:
                key = self._login_alert_key(sec_uid)
                alerted = self.db.get_config(key) == "1"
                if not alerted and self.monitor.notify_login_required(sec_uid):
                    self.db.set_config(key, "1")
            return {"ok": False, "reason": reason or status, "videos_sent": 0}
        items = payload.get("items")
        if not isinstance(items, list):
            with self._lock:
                self._last_dispatched.pop(sec_uid, None)
            return {"ok": False, "reason": "invalid_items", "videos_sent": 0}
        result = self.monitor.process_snapshot(sec_uid, items)
        if result.get("ok"):
            self.db.delete_config(self._login_alert_key(sec_uid))
        else:
            with self._lock:
                self._last_dispatched.pop(sec_uid, None)
        return result

    def submit_status(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        def count(value: Any) -> int:
            try:
                return max(0, int(value))
            except (TypeError, ValueError):
                return 0

        state = str(payload.get("state") or "").strip()
        if state not in STATUS_STATES:
            return {"ok": False, "reason": "invalid_status"}
        with self._lock:
            status: Dict[str, Any] = {"state": state, "item_count": count(payload.get("item_count"))}
            for key in ("response_item_count", "dom_item_count"):
                if key in payload:
                    status[key] = count(payload.get(key))
                elif key in self._status:
                    status[key] = self._status[key]
            self._status = status
        return {"ok": True}

    def get_status(self) -> Dict[str, Any]:
        with self._lock:
            return {"ok": True, **self._status}


class DouyinBridgeServer:
    """仅绑定 localhost 的 Chrome 扩展桥接服务。"""

    def __init__(self, collector: DouyinExtensionCollector, host: str = "127.0.0.1", port: int = DEFAULT_PORT, worker=None):
        self.collector = collector
        self.host = host
        self.port = port
        self.worker = worker
        self.httpd: Optional[ThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None

    def _create_server(self) -> ThreadingHTTPServer:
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
                    self._send(200, {"ok": True, "service": "openwatch-douyin-extension"})
                elif path == "/douyin/jobs":
                    self._send(200, {"ok": True, "jobs": collector.get_jobs()})
                elif path == "/douyin/status":
                    self._send(200, collector.get_status())
                else:
                    self._send(404, {"ok": False, "reason": "not_found"})

            def do_POST(self):
                path = urlparse(self.path).path
                if path not in ("/douyin/snapshot", "/douyin/status"):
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
                result = collector.submit_snapshot(payload) if path == "/douyin/snapshot" else collector.submit_status(payload)
                self._send(200 if result.get("ok") else 422, result)

        return ThreadingHTTPServer((self.host, self.port), Handler)

    def start(self) -> int:
        if self.httpd is None:
            self.httpd = self._create_server()
            self.port = self.httpd.server_address[1]
        if self.worker is not None:
            self.worker.start()
        self._thread = threading.Thread(target=self.httpd.serve_forever, name="douyin-bridge", daemon=True)
        self._thread.start()
        return self.port

    def serve_forever(self) -> None:
        if self.httpd is None:
            self.httpd = self._create_server()
            self.port = self.httpd.server_address[1]
        if self.worker is not None:
            self.worker.start()
        try:
            self.httpd.serve_forever()
        finally:
            if self.worker is not None:
                self.worker.stop()
            self.httpd.server_close()

    def stop(self) -> None:
        if self.httpd is not None:
            self.httpd.shutdown()
            self.httpd.server_close()
            self.httpd = None
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None
        if self.worker is not None:
            self.worker.stop()


def build_analyzer(db: DatabaseManager, notifier: NotificationSender, config, log=None):
    from douyin_analyzer import DEFAULT_ASR_MODEL, DouyinAnalyzer, DouyinSummarizer, DouyinTranscriber

    asr_model = str(config.get("douyin_asr_model", DEFAULT_ASR_MODEL) or DEFAULT_ASR_MODEL)
    return DouyinAnalyzer(
        db,
        notifier,
        config=config,
        transcriber=DouyinTranscriber(asr_model=asr_model),
        summarizer=DouyinSummarizer(config),
        log=log,
    )


def _analyze_result(aweme_id: str, result: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "aweme_id": aweme_id,
        "state": result.get("state"),
        "transcript_chars": len(result.get("transcript") or ""),
        "has_summary": bool(result.get("summary")),
        "error": result.get("error") or "",
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="OpenWatch 抖音公开账号视频监控")
    parser.add_argument(
        "command", nargs="?", default="list",
        choices=["add", "list", "remove", "enable", "set-interval", "auth", "set-config", "config", "analyze", "bridge"],
    )
    parser.add_argument("--sec-uid")
    parser.add_argument("--profile-url", default="")
    parser.add_argument("--name")
    parser.add_argument("--interval", type=int, default=DEFAULT_INTERVAL_SECONDS)
    parser.add_argument("--aweme-id")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--key")
    parser.add_argument("--value")
    args = parser.parse_args(argv)
    db = DatabaseManager()

    if args.command == "list":
        for account in db.get_douyin_accounts(enabled_only=False):
            state = "启用" if account["enabled"] else "停用"
            baseline = "基线已建立" if account["baseline_ready"] else "待首次快照"
            print(f"{state} | {account['interval_seconds']} 秒 | {account['account_name']} | {account['sec_uid']} | {baseline}")
        return 0

    if args.command == "bridge":
        log = lambda message: print(message, flush=True)
        monitor = DouyinMonitor(db)
        config = ConfigManager(db)
        from douyin_analyzer import DouyinAnalysisWorker

        analyzer = build_analyzer(db, monitor.notifier, config, log=log)
        worker = DouyinAnalysisWorker(db, analyzer, log=log)
        collector = DouyinExtensionCollector(db, monitor, log=log)
        DouyinBridgeServer(collector, port=args.port, worker=worker).serve_forever()
        return 0

    if args.command == "add":
        monitor = DouyinMonitor(db)
        source = args.sec_uid or args.profile_url
        if not source or not args.name:
            parser.error("add 需要 --sec-uid 或 --profile-url，以及 --name")
        sec_uid = normalize_sec_uid(source)
        if not sec_uid:
            parser.error("无法从 --sec-uid/--profile-url 识别 sec_uid")
        ok = monitor.add_account(sec_uid, args.name, args.profile_url, args.interval)
        print(json.dumps({
            "ok": ok, "sec_uid": sec_uid, "account_name": args.name,
            "profile_url": DouyinMonitor.profile_url(sec_uid), "baseline": "pending_first_snapshot",
        }, ensure_ascii=False))
        return 0 if ok else 1

    if args.command in ("remove", "enable", "set-interval"):
        sec_uid = normalize_sec_uid(args.sec_uid) or str(args.sec_uid or "").strip()
        if not sec_uid:
            parser.error(f"{args.command} 需要 --sec-uid")
        if args.command == "remove":
            ok = db.set_douyin_account_enabled(sec_uid, 0)
            print(json.dumps({"ok": ok, "sec_uid": sec_uid, "enabled": False}, ensure_ascii=False))
        elif args.command == "enable":
            ok = db.set_douyin_account_enabled(sec_uid, 1)
            print(json.dumps({"ok": ok, "sec_uid": sec_uid, "enabled": True}, ensure_ascii=False))
        else:
            ok = db.set_douyin_account_interval(sec_uid, args.interval)
            print(json.dumps({"ok": ok, "sec_uid": sec_uid, "interval_seconds": args.interval}, ensure_ascii=False))
        return 0 if ok else 1

    config = ConfigManager(db)

    if args.command == "auth":
        api_key = getpass.getpass("抖音 AI 接口 API Key（输入不回显）: ").strip()
        if not api_key:
            print(json.dumps({"ok": False, "reason": "empty_key"}, ensure_ascii=False))
            return 1
        ok = config.set("douyin_llm_api_key", api_key)
        print(json.dumps({"ok": ok, "llm_configured": bool(ok)}, ensure_ascii=False))
        return 0 if ok else 1

    if args.command == "set-config":
        key = str(args.key or "").strip()
        value = str(args.value or "").strip()
        if key not in NON_SECRET_CONFIG_KEYS:
            parser.error(f"set-config 只支持: {', '.join(NON_SECRET_CONFIG_KEYS)}；密钥请用 auth 子命令")
        if not value:
            parser.error("set-config 需要 --value")
        ok = config.set(key, value)
        print(json.dumps({"ok": ok, "key": key, "value": value}, ensure_ascii=False))
        return 0 if ok else 1

    if args.command == "config":
        from douyin_analyzer import DEFAULT_ASR_MODEL, DEFAULT_LLM_BASE_URL, DEFAULT_LLM_MODEL

        print(json.dumps({
            "douyin_llm_base_url": config.get("douyin_llm_base_url", "") or DEFAULT_LLM_BASE_URL,
            "douyin_llm_model": config.get("douyin_llm_model", "") or DEFAULT_LLM_MODEL,
            "douyin_asr_model": config.get("douyin_asr_model", "") or DEFAULT_ASR_MODEL,
            "llm_configured": bool(str(config.get("douyin_llm_api_key", "") or "").strip()),
        }, ensure_ascii=False))
        return 0

    if args.command == "analyze":
        log = lambda message: print(message, flush=True)
        analyzer = build_analyzer(db, DouyinMonitor(db).notifier, config, log=log)
        if args.aweme_id:
            row = db.get_douyin_video(args.aweme_id)
            if not row:
                print(json.dumps({"ok": False, "reason": "video_not_found", "aweme_id": args.aweme_id}, ensure_ascii=False))
                return 1
            result = analyzer.process_row(row)
            print(json.dumps({"ok": result.get("state") != "failed", **_analyze_result(args.aweme_id, result)}, ensure_ascii=False))
            return 0 if result.get("state") != "failed" else 1
        rows = db.list_douyin_analysis_candidates()
        results = [_analyze_result(str(row["aweme_id"]), analyzer.process_row(row)) for row in rows]
        ok = all(item["state"] != "failed" for item in results)
        print(json.dumps({"ok": ok, "processed": len(results), "results": results}, ensure_ascii=False))
        return 0 if ok else 1

    parser.error(f"未知命令: {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
