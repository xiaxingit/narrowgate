"""仅供本机 Chrome 扩展更新微信公众号后台会话的桥接服务。"""

import hmac
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Dict, Optional
from urllib.parse import urlparse


MAX_SESSION_BODY_BYTES = 64 * 1024
PAIRING_HEADER = "X-OpenWatch-Pairing-Code"


class WechatSessionUpdater:
    """验证扩展配对码后，原子更新本机会话配置。"""

    def __init__(self, config, reload_session: Callable[[], None]):
        self.config = config
        self.reload_session = reload_session

    def update(self, payload: Dict[str, Any], pairing_code: str) -> Dict[str, Any]:
        # 配对码可由独立 CLI 进程在守护进程启动后创建，先刷新本地缓存。
        refresh = getattr(self.config, "refresh", None)
        if callable(refresh):
            refresh()
        expected_code = str(self.config.get("wechat_extension_pairing_code", ""))
        if not expected_code or not pairing_code or not hmac.compare_digest(expected_code, pairing_code):
            return {"ok": False, "reason": "unauthorized"}

        cookie = payload.get("cookie")
        token = payload.get("token")
        if (
            not isinstance(cookie, str)
            or not isinstance(token, str)
            or not cookie.strip()
            or not token.strip()
            or len(cookie) > 60_000
            or len(token) > 256
            or "\r" in cookie
            or "\n" in cookie
            or "\r" in token
            or "\n" in token
        ):
            return {"ok": False, "reason": "invalid_session"}

        if not self.config.set_wechat_mp_session(cookie.strip(), token.strip()):
            return {"ok": False, "reason": "save_failed"}
        self.config.set("wechat_rate_limited_until", "0")
        self.reload_session()
        return {"ok": True}


class WechatSessionBridgeServer:
    """只监听 localhost 的会话更新 HTTP 服务。"""

    def __init__(self, updater: WechatSessionUpdater, host: str = "127.0.0.1", port: int = 18766):
        self.updater = updater
        self.host = host
        self.port = port
        self.httpd: Optional[ThreadingHTTPServer] = None
        self.thread: Optional[threading.Thread] = None

    def start(self) -> None:
        if self.httpd:
            return
        updater = self.updater

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, _format, *_args):
                # 请求体可能含 Cookie，禁止默认访问日志。
                return

            def _send_json(self, status: int, payload: Dict[str, Any]) -> None:
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if urlparse(self.path).path == "/health":
                    self._send_json(200, {"ok": True, "service": "openwatch-wechat-session"})
                    return
                self._send_json(404, {"ok": False, "reason": "not_found"})

            def do_POST(self):
                if urlparse(self.path).path != "/wechat/session":
                    self._send_json(404, {"ok": False, "reason": "not_found"})
                    return
                try:
                    content_length = int(self.headers.get("Content-Length", "0"))
                    if content_length <= 0 or content_length > MAX_SESSION_BODY_BYTES:
                        self._send_json(400, {"ok": False, "reason": "invalid_body_size"})
                        return
                    payload = json.loads(self.rfile.read(content_length).decode("utf-8"))
                    if not isinstance(payload, dict):
                        raise ValueError("payload must be an object")
                except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
                    self._send_json(400, {"ok": False, "reason": "invalid_json"})
                    return

                result = updater.update(payload, self.headers.get(PAIRING_HEADER, ""))
                status = 200 if result.get("ok") else (401 if result.get("reason") == "unauthorized" else 400)
                self._send_json(status, result)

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
